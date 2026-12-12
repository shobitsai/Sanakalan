"""
One contract, every implementation: the memory and PostgreSQL (SQLAlchemy)
repositories must behave identically. PostgreSQL runs when TEST_DATABASE_URL
is set and the database is migrated (`make test-integration` does both):

    TEST_DATABASE_URL=postgresql://postgres:postgres@127.0.0.1:5432/sankalan pytest tests/db
"""

import os

import pytest

from app.db.memory import InMemoryRepository
from app.db.models import ArtifactRef, ChatMessage, DocumentVersion, MessageRole, Session, SessionStatus, VersionKind
from app.decisions import Decision, DecisionOption, DecisionStatus
from app.requirements import GuidelineDocument, RequirementSet, Resolution, SourcedRule
from app.validation import CheckFamily, LedgerStatus, ValidationResult
from app.workflow.models import StageRecord, StageStatus, WorkflowOptions, WorkflowRun, WorkflowStatus

DATABASE_URL = os.getenv("TEST_DATABASE_URL")


@pytest.fixture(params=["memory", "postgres"])
async def repo(request):
    if request.param == "memory":
        repository = InMemoryRepository()
    else:
        if not DATABASE_URL:
            pytest.skip("TEST_DATABASE_URL not set")
        from app.db.sql.repository import SqlRepository

        repository = SqlRepository(DATABASE_URL)
    await repository.initialize()
    created: list[str] = []
    repository.created = created  # sessions to clean up
    yield repository
    for session_id in created:
        await repository.delete_session(session_id)
    await repository.close()


async def _session(repo, **fields) -> Session:
    session = await repo.add_session(Session(title="T", journal_id="ieee", article_type="journal", **fields))
    repo.created.append(session.id)
    return session


async def test_session_lifecycle(repo):
    session = await _session(repo)
    assert (await repo.get_session(session.id)).title == "T"
    updated = await repo.update_session(session.id, status=SessionStatus.AWAITING_INPUT, active_run_id="run-1")
    assert (updated.status, updated.active_run_id) == (SessionStatus.AWAITING_INPUT, "run-1")
    assert updated.updated_at >= session.updated_at
    cleared = await repo.update_session(session.id, active_run_id=None)
    assert cleared.active_run_id is None
    await repo.delete_session(session.id)
    assert await repo.get_session(session.id) is None
    assert await repo.get_session("missing") is None


async def test_sessions_listed_most_recent_first(repo):
    first, second = await _session(repo), await _session(repo)
    await repo.update_session(first.id, title="touched")
    ids = [s.id for s in await repo.list_sessions(500)]
    assert ids.index(first.id) < ids.index(second.id)


async def test_sessions_by_status(repo):
    running, idle = await _session(repo), await _session(repo)
    await repo.update_session(running.id, status=SessionStatus.RUNNING)
    ids = {s.id for s in await repo.list_sessions_with_status(SessionStatus.RUNNING)}
    assert running.id in ids and idle.id not in ids


async def test_messages_keep_order_and_data(repo):
    session = await _session(repo)
    for i, role in enumerate([MessageRole.USER, MessageRole.ASSISTANT, MessageRole.EVENT]):
        await repo.add_message(ChatMessage(session_id=session.id, role=role, content=f"m{i}",
                                           data={"questions": [{"id": f"q{i}"}]}))
    messages = await repo.list_messages(session.id)
    assert [m.content for m in messages] == ["m0", "m1", "m2"]
    assert messages[1].data == {"questions": [{"id": "q1"}]}


async def test_versions_and_cascade_delete(repo):
    session = await _session(repo)
    ref = ArtifactRef(bucket="outputs", key=f"sessions/{session.id}/v1/paper.tex", content_type="text/x-tex")
    v1 = await repo.add_version(DocumentVersion(session_id=session.id, number=1, kind=VersionKind.ORIGINAL,
                                                journal_id="ieee", article_type="journal"))
    v2 = await repo.add_version(DocumentVersion(session_id=session.id, number=2, kind=VersionKind.FORMATTED,
                                                parent_id=v1.id, journal_id="ieee", article_type="journal",
                                                artifacts={"tex": ref}, compiled=True, validation_passed=False,
                                                error_count=2, warning_count=1))
    assert [v.number for v in await repo.list_versions(session.id)] == [1, 2]
    loaded = await repo.get_version(v2.id)
    assert loaded.artifacts["tex"] == ref and loaded.parent_id == v1.id and loaded.error_count == 2
    await repo.delete_session(session.id)
    assert await repo.list_versions(session.id) == [] and await repo.list_messages(session.id) == []

# ── workflow runs, decisions, validation ledger ───────────────

async def _version(repo, session, number=1, **fields):
    return await repo.add_version(DocumentVersion(session_id=session.id, number=number, kind=VersionKind.ORIGINAL,
                                                  journal_id="ieee", article_type="journal", **fields))


async def test_versions_keep_their_lineage_fields(repo):
    session = await _session(repo)
    version = await _version(repo, session, created_by_stage="formatting", changed_sections=["abstract", "section:Intro"])
    loaded = await repo.get_version(version.id)
    assert (loaded.created_by_stage, loaded.changed_sections) == ("formatting", ["abstract", "section:Intro"])


async def test_workflow_runs(repo):
    session = await _session(repo)
    stage = StageRecord(name="plan", title="Plan", implemented=True)
    run = await repo.add_run(WorkflowRun(session_id=session.id, options=WorkflowOptions(autopilot=True), stages=[stage]))
    assert (await repo.get_run(run.id)).options.autopilot is True
    assert await repo.get_run("missing") is None

    stages = [stage.model_copy(update={"status": StageStatus.WAITING, "runs": 1}).model_dump(mode="json")]
    updated = await repo.update_run(run.id, status=WorkflowStatus.AWAITING_INPUT, current_stage="plan", stages=stages)
    assert (updated.status, updated.current_stage, updated.stage("plan").status) == (
        WorkflowStatus.AWAITING_INPUT, "plan", StageStatus.WAITING)
    assert updated.updated_at >= run.updated_at
    later = await repo.add_run(WorkflowRun(session_id=session.id))
    assert (await repo.latest_run(session.id)).id == later.id
    waiting = {r.id for r in await repo.list_runs_with_status(WorkflowStatus.AWAITING_INPUT)}
    assert run.id in waiting and later.id not in waiting


async def test_decisions(repo):
    session = await _session(repo)
    run = await repo.add_run(WorkflowRun(session_id=session.id))
    asked = await repo.add_decision(Decision(
        session_id=session.id, run_id=run.id, key="plan.approve", stage="plan", kind="approve", prompt="OK?",
        options=[DecisionOption(id="approve", label="Approve")], recommended="approve", autopilot=True,
        context={"rule": "r1"},
    ))
    other = await repo.add_decision(Decision(session_id=session.id, run_id=run.id, key="k2", stage="formatting",
                                             kind="text", prompt="Keywords?"))
    pending = await repo.list_decisions(session.id, run.id, DecisionStatus.PENDING)
    assert [d.id for d in pending] == [asked.id, other.id]
    assert pending[0].options[0].label == "Approve" and pending[0].context == {"rule": "r1"}

    await repo.save_decision(asked.resolved("approve", "autopilot"))
    answered = await repo.list_decisions(session.id, run.id, DecisionStatus.ANSWERED)
    assert [(d.key, d.answer, d.answered_by) for d in answered] == [("plan.approve", "approve", "autopilot")]
    assert len(await repo.list_decisions(session.id)) == 2


async def test_ledger_is_per_version_and_cascades(repo):
    session = await _session(repo)
    v1, v2 = await _version(repo, session, 1), await _version(repo, session, 2)
    await repo.add_result(ValidationResult(session_id=session.id, version_id=v1.id, check_family=CheckFamily.FORMATTING,
                                           status=LedgerStatus.PASSED, summary="ok", details={"errors": 0}))
    assert [r.details for r in await repo.list_results(v1.id)] == [{"errors": 0}]
    assert await repo.list_results(v2.id) == []

    run = await repo.add_run(WorkflowRun(session_id=session.id))
    await repo.add_decision(Decision(session_id=session.id, run_id=run.id, key="k", stage="plan", kind="text", prompt="?"))
    await repo.delete_session(session.id)
    assert await repo.latest_run(session.id) is None
    assert await repo.list_decisions(session.id) == [] and await repo.list_results(v1.id) == []


async def test_guidelines(repo):
    session, other = await _session(repo), await _session(repo)
    rule = SourcedRule(setting="max_pages", value=10, quote="Papers are limited to 10 pages.", origin="guideline",
                       source="guide.pdf")
    first = await repo.add_guideline(GuidelineDocument(session_id=session.id, kind="pdf", label="guide.pdf",
                                                       text="Papers are limited to 10 pages.", rules=[rule],
                                                       notes=["Ignored one rule."]))
    await repo.add_guideline(GuidelineDocument(session_id=other.id, kind="text", label="x", text="y"))
    [stored] = await repo.list_guidelines(session.id)
    assert (stored.id, stored.kind, stored.rules, stored.notes) == (first.id, "pdf", [rule], ["Ignored one rule."])

    assert not await repo.delete_guideline(other.id, first.id)  # another paper's guideline
    assert await repo.delete_guideline(session.id, first.id)
    assert await repo.list_guidelines(session.id) == [] and not await repo.delete_guideline(session.id, first.id)


async def test_requirement_sets_are_numbered_per_paper_and_cascade(repo):
    session = await _session(repo)
    assert await repo.latest_requirement_set(session.id) is None
    for number in (1, 2):
        await repo.add_requirement_set(RequirementSet(
            session_id=session.id, number=number, journal_id="ieee", article_type="journal",
            overrides={"limits": {"max_pages": 8 + number}},
            resolutions=[Resolution(key="rule:max_pages", choice="apply", summary="page limit", fingerprint="f")],
        ))
    with pytest.raises(Exception):  # the number must be the next one
        await repo.add_requirement_set(RequirementSet(session_id=session.id, number=2, journal_id="ieee",
                                                      article_type="journal"))
    sets = await repo.list_requirement_sets(session.id)
    assert [(s.number, s.overrides) for s in sets] == [(1, {"limits": {"max_pages": 9}}),
                                                       (2, {"limits": {"max_pages": 10}})]
    assert (await repo.latest_requirement_set(session.id)).resolutions[0].choice == "apply"
    await repo.add_guideline(GuidelineDocument(session_id=session.id, kind="text", label="x", text="y"))
    await repo.delete_session(session.id)
    assert await repo.list_requirement_sets(session.id) == [] and await repo.list_guidelines(session.id) == []


async def test_review_reports_are_found_by_content_and_cascade(repo):
    from app.review.models import CouncilIssue, CriterionResult, ReviewReport

    session = await _session(repo)
    v1, v2 = await _version(repo, session), await _version(repo, session, number=2)

    def report(version, content="h1", available=True, rubric="r1"):
        return ReviewReport(
            session_id=session.id, version_id=version.id, rubric_version=rubric, content_hash=content,
            available=available, overall=3.4 if available else None, passed=False if available else None,
            pass_score=3.0, criteria=[CriterionResult(id="novelty", name="Novelty", score=2.5, scores={"A": 2, "B": 3})],
            issues=[CouncilIssue(id="I1", severity="major", criterion="novelty", section="Introduction",
                                 problem="p", suggestion="s", raised_by=["A"])],
        )

    first = await repo.add_review(report(v1))
    await repo.add_review(report(v2, available=False))  # not run: never reused
    await repo.add_review(report(v2, content="h2"))
    assert [r.version_id for r in await repo.list_reviews(session.id)] == [v1.id, v2.id, v2.id]
    assert await repo.get_review(session.id, first.id) == first
    assert await repo.get_review("other", first.id) is None
    assert (await repo.find_review(session.id, "h1", "r1")).id == first.id
    assert await repo.find_review(session.id, "h1", "r2") is None  # another rubric
    assert await repo.find_review(session.id, "h3", "r1") is None
    await repo.delete_session(session.id)
    assert await repo.list_reviews(session.id) == []
