"""The full workflow end to end (fake agent/compiler, memory + local storage)."""

import asyncio

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.db.memory import InMemoryRepository
from app.db.models import SessionStatus, VersionKind
from app.decisions import DecisionStatus
from app.services.errors import (
    InvalidDecisionAnswerError,
    NotAwaitingDecisionsError,
    NotAwaitingInputError,
    RunInProgressError,
    UnknownDecisionError,
    WorkflowInProgressError,
)
from app.similarity import SimilarityEngine, SimilarityFinding, SimilarityReport
from app.validation import CheckFamily, LedgerStatus
from app.versions import PDF, TEX
from app.workflow.models import StageStatus, WorkflowOptions, WorkflowStatus
from tests.samples import PAPER
from tests.stubs import FakeCompiler

STAGES = ["intake", "requirements", "plan", "baseline", "revision", "humanisation", "formatting",
          "final_validation", "approval"]


async def _paper(ws, journal="generic"):
    session = await ws.sessions.create(journal_id=journal)
    original, _ = await ws.intake.add_text(session.id, PAPER)
    return session, original


async def _start(ws, session_id, **options):
    await ws.workflow.start(session_id, **options)
    return await ws.workflow.wait(session_id)


async def _decide(ws, session_id, by_key):
    """Answer the pending decisions by key (decision ids are generated)."""
    pending = await ws.workflow.decisions(session_id, pending_only=True)
    await ws.workflow.decide(session_id, {d.id: by_key(d) if callable(by_key) else by_key.get(d.key) for d in pending})
    return await ws.workflow.wait(session_id)


async def _pending_keys(ws, session_id):
    return [d.key for d in await ws.workflow.decisions(session_id, pending_only=True)]


# ── the happy path ────────────────────────────────────────────

async def test_a_full_run_ends_with_an_approved_final_version(make_workspace):
    ws = make_workspace()
    session, original = await _paper(ws)

    events = await _start(ws, session.id)
    assert events[-1].type == "decisions"
    assert await _pending_keys(ws, session.id) == ["plan.approve"]
    assert (await ws.sessions.get(session.id)).status == SessionStatus.AWAITING_INPUT

    events = await _decide(ws, session.id, {"plan.approve": "approve"})
    assert events[-1].type == "decisions"
    assert await _pending_keys(ws, session.id) == ["approval.final"]
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.AWAITING_INPUT and run.current_stage == "approval"
    assert [s.name for s in run.stages] == STAGES
    status = {s.name: s.status for s in run.stages}
    assert status["baseline"] == status["formatting"] == status["final_validation"] == StageStatus.COMPLETED
    assert status["revision"] == status["humanisation"] == StageStatus.SKIPPED
    formatted = await ws.versions.get(session.id, run.stage("formatting").version_id)
    assert (formatted.kind, formatted.parent_id, formatted.created_by_stage) == (VersionKind.FORMATTED, original.id, "formatting")
    assert formatted.changed_sections == []  # a compliant paper: new layout, same content

    events = await _decide(ws, session.id, {"approval.final": "approve"})
    assert events[-1].type == "done"
    run = await ws.workflow.latest(session.id)
    final = await ws.versions.get(session.id, run.final_version_id)
    assert run.status == WorkflowStatus.COMPLETED
    assert (final.kind, final.parent_id, final.created_by_stage) == (VersionKind.FINAL, formatted.id, "approval")
    assert {TEX, PDF} <= set(final.artifacts)
    assert (await ws.versions.file(session.id, final.id, TEX)).data == (await ws.versions.file(session.id, formatted.id, TEX)).data
    session = await ws.sessions.get(session.id)
    assert (session.status, session.current_version_id) == (SessionStatus.COMPLETED, final.id)

    approvals = await ws.workflow.ledger(session.id, final.id)
    assert [(r.check_family, r.status) for r in approvals] == [(CheckFamily.APPROVAL, LedgerStatus.PASSED)]
    families = {r.check_family: r.status for r in await ws.workflow.ledger(session.id, formatted.id)}
    assert families == {CheckFamily.FORMATTING: LedgerStatus.PASSED, CheckFamily.SIMILARITY: LedgerStatus.SKIPPED,
                        CheckFamily.REVIEW: LedgerStatus.SKIPPED}

    decisions = await ws.workflow.decisions(session.id)
    assert {(d.key, d.status, d.answered_by) for d in decisions} == {
        ("plan.approve", DecisionStatus.ANSWERED, "user"), ("approval.final", DecisionStatus.ANSWERED, "user")}


async def test_stage_events_stream_with_the_run_timeline(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    events = await _start(ws, session.id)
    stages = [(e.data["stage"], e.data["status"]) for e in events if e.type == "stage"]
    assert stages[:3] == [("intake", "running"), ("intake", "completed"), ("requirements", "running")]
    assert stages[-1] == ("plan", "waiting")
    assert events[-1].data["decisions"][0]["key"] == "plan.approve"


async def test_autopilot_approves_the_plan_but_never_the_final_version(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    events = await _start(ws, session.id, autopilot=True)
    assert events[-1].type == "decisions"
    assert await _pending_keys(ws, session.id) == ["approval.final"]
    plan = next(d for d in await ws.workflow.decisions(session.id) if d.key == "plan.approve")
    assert (plan.status, plan.answer, plan.answered_by) == (DecisionStatus.ANSWERED, "approve", "autopilot")


async def test_formatting_questions_become_decisions(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws, journal="elsevier")
    await _start(ws, session.id, autopilot=True)
    # the Requirements stage finds what the paper lacks first (HITL-1, never autopilot): keep the rules
    keys = await _pending_keys(ws, session.id)
    assert "document:front_matter.highlights" in keys and all(k.startswith("document:") for k in keys)
    await _decide(ws, session.id, lambda d: "fix")
    pending = await ws.workflow.decisions(session.id, pending_only=True)
    assert pending and all(d.stage == "formatting" and not d.autopilot for d in pending)
    assert "front_matter.highlights:highlights" in {d.key for d in pending}

    await _decide(ws, session.id, lambda d: "Not applicable." if d.kind == "text" else None)
    run = await ws.workflow.latest(session.id)
    assert run.stage("formatting").status == StageStatus.COMPLETED
    assert await _pending_keys(ws, session.id) in (["approval.final"], ["final.escalate"])


# ── stopping ──────────────────────────────────────────────────

async def test_rejecting_the_plan_stops_without_changes(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    events = await _decide(ws, session.id, {"plan.approve": "stop"})
    assert events[-1].type == "done"
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.STOPPED and run.final_version_id is None
    assert len(await ws.versions.list(session.id)) == 1
    assert (await ws.sessions.get(session.id)).status == SessionStatus.COMPLETED


async def test_not_approving_keeps_the_candidate_as_a_draft(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id, autopilot=True)
    await _decide(ws, session.id, {"approval.final": "not_yet"})
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.STOPPED
    assert [v.kind for v in await ws.versions.list(session.id)] == [VersionKind.ORIGINAL, VersionKind.FORMATTED]


async def test_stop_cancels_pending_decisions(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    run = await ws.workflow.stop(session.id)
    assert run.status == WorkflowStatus.STOPPED
    assert [d.status for d in await ws.workflow.decisions(session.id)] == [DecisionStatus.CANCELLED]
    with pytest.raises(NotAwaitingDecisionsError):
        await ws.workflow.decide(session.id, {})


# ── guard rails ───────────────────────────────────────────────

async def test_decisions_are_checked(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    (plan,) = await ws.workflow.decisions(session.id, pending_only=True)
    with pytest.raises(UnknownDecisionError):
        await ws.workflow.decide(session.id, {"nope": "approve"})
    with pytest.raises(InvalidDecisionAnswerError, match="required"):
        await ws.workflow.decide(session.id, {})
    with pytest.raises(InvalidDecisionAnswerError, match="not one of the options"):
        await ws.workflow.decide(session.id, {plan.id: "maybe"})
    assert (await ws.workflow.latest(session.id)).status == WorkflowStatus.AWAITING_INPUT


async def test_one_thing_at_a_time_per_session(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    with pytest.raises(WorkflowInProgressError):
        await ws.workflow.start(session.id)
    with pytest.raises(WorkflowInProgressError):
        await ws.runs.start(session.id)
    with pytest.raises(NotAwaitingInputError):  # chat answers are not workflow decisions
        await ws.runs.answer(session.id, {})
    await ws.workflow.stop(session.id)
    await ws.runs.start(session.id)  # free again
    await ws.runs.wait(session.id)


async def test_no_workflow_while_the_chat_agent_works_or_waits(make_workspace):
    gate = asyncio.Event()
    ws = make_workspace(compiler=FakeCompiler(gate=gate))
    session, _ = await _paper(ws)
    await ws.runs.start(session.id)
    with pytest.raises(RunInProgressError):
        await ws.workflow.start(session.id)
    gate.set()
    await ws.runs.wait(session.id)

    other, _ = await _paper(ws, journal="elsevier")
    await ws.runs.start(other.id)
    await ws.runs.wait(other.id)  # waiting for answers
    with pytest.raises(Exception, match="waiting for your answers"):
        await ws.workflow.start(other.id)


# ── plagiarism findings ───────────────────────────────────────

class FlaggingEngine(SimilarityEngine):
    name = "fake"

    async def check(self, manuscript, version_id, only_parts=None):
        return SimilarityReport(engine=self.name, available=True, similarity_index=0.3, findings=[
            SimilarityFinding(id="f1", part="section:Introduction", text="Video is big [1].",
                              source_title="A Survey", score=0.91, method="lexical", label="uncited"),
        ])


async def test_flagged_passages_are_never_decided_by_autopilot(make_workspace):
    ws = make_workspace(similarity=FlaggingEngine())
    session, original = await _paper(ws)
    await _start(ws, session.id, autopilot=True)
    (finding,) = await ws.workflow.decisions(session.id, pending_only=True)
    assert (finding.key, finding.stage, finding.recommended) == ("finding:f1", "baseline", "rewrite")
    baseline = (await ws.workflow.latest(session.id)).stage("baseline").summary
    assert baseline.startswith("Plagiarism: 1 passage flagged — needs your decision · Council review: ")
    assert {r.check_family: r.status for r in await ws.workflow.ledger(session.id, original.id)}[
        CheckFamily.SIMILARITY] == LedgerStatus.FAILED

    await _decide(ws, session.id, {"finding:f1": "cite"})
    run = await ws.workflow.latest(session.id)
    assert run.stage("baseline").summary.startswith("Plagiarism: your decision recorded for 1 flagged passage · ")
    assert run.stage("revision").summary.startswith("Not run")  # no revision model in these tests
    # the flagged passage is unchanged and was not kept as is → still open → the revision changed nothing → escalate
    assert await _pending_keys(ws, session.id) == ["final.escalate"]
    await _decide(ws, session.id, {"final.escalate": "accept"})
    assert await _pending_keys(ws, session.id) == ["approval.final"]


# ── the ledger is per exact version ───────────────────────────

async def test_final_validation_checks_versions_it_has_no_result_for(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await ws.runs.start(session.id)  # a chat run: a formatted version with no ledger entries
    await ws.runs.wait(session.id)
    chat_version = (await ws.versions.list(session.id))[-1]
    assert await ws.workflow.ledger(session.id, chat_version.id) == []

    await _start(ws, session.id, autopilot=True)
    run = await ws.workflow.latest(session.id)
    candidate = run.stage("formatting").version_id
    assert candidate != chat_version.id
    assert {r.check_family for r in await ws.workflow.ledger(session.id, candidate)} == {
        CheckFamily.FORMATTING, CheckFamily.SIMILARITY, CheckFamily.REVIEW}
    # the run started from the chat version: only its baseline checks are recorded there
    assert {r.check_family for r in await ws.workflow.ledger(session.id, chat_version.id)} == {
        CheckFamily.SIMILARITY, CheckFamily.REVIEW}


# ── restarts ──────────────────────────────────────────────────

async def test_a_paused_run_survives_a_restart(make_workspace, tmp_path):
    repository, saver = InMemoryRepository(), InMemorySaver()
    ws = make_workspace(repository=repository, checkpointer=saver)
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    await ws.aclose()

    restarted = make_workspace(repository=repository, checkpointer=saver)
    await restarted.recover()
    assert (await restarted.workflow.latest(session.id)).status == WorkflowStatus.AWAITING_INPUT
    events = await _decide(restarted, session.id, {"plan.approve": "approve"})
    assert events[-1].type == "decisions"


async def test_a_running_run_continues_after_a_restart(make_workspace):
    repository, saver, gate = InMemoryRepository(), InMemorySaver(), asyncio.Event()
    ws = make_workspace(compiler=FakeCompiler(gate=gate), repository=repository, checkpointer=saver)
    session, _ = await _paper(ws)
    await ws.workflow.start(session.id, autopilot=True)
    while (await ws.workflow.latest(session.id)).current_stage != "formatting":
        await asyncio.sleep(0.01)
    await ws.aclose()  # the server stops mid-formatting
    assert (await ws.workflow.latest(session.id)).status == WorkflowStatus.RUNNING

    restarted = make_workspace(repository=repository, checkpointer=saver)
    await restarted.recover()
    events = await restarted.workflow.wait(session.id)
    assert events[-1].type == "decisions"
    assert await _pending_keys(restarted, session.id) == ["approval.final"]


async def test_a_session_left_busy_by_a_stop_while_closing_its_run_is_released(make_workspace):
    repository, saver = InMemoryRepository(), InMemorySaver()
    ws = make_workspace(repository=repository, checkpointer=saver)
    session, _ = await _paper(ws)
    await _start(ws, session.id, autopilot=True)
    await _decide(ws, session.id, {"approval.final": "approve"})
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.COMPLETED
    # the server stopped after the run was recorded as completed, before the session was freed
    await ws.sessions.update(session.id, status=SessionStatus.RUNNING)
    said = len(await ws.sessions.messages(session.id))
    await ws.aclose()

    restarted = make_workspace(repository=repository, checkpointer=saver)
    await restarted.recover()
    assert (await restarted.sessions.get(session.id)).status == SessionStatus.COMPLETED
    messages = await restarted.sessions.messages(session.id)
    assert len(messages) == said + 1 and messages[-1].content == run.outcome


async def test_a_run_without_its_checkpoint_is_marked_failed(make_workspace):
    repository = InMemoryRepository()
    ws = make_workspace(repository=repository)
    session, _ = await _paper(ws)
    await _start(ws, session.id)

    restarted = make_workspace(repository=repository)  # memory checkpointer: the pause is gone
    await restarted.recover()
    run = await restarted.workflow.latest(session.id)
    assert run.status == WorkflowStatus.FAILED and "run it again" in run.outcome
    assert (await restarted.sessions.get(session.id)).status == SessionStatus.FAILED


async def test_a_crash_fails_the_run_and_its_stage(make_workspace):
    ws = make_workspace(compiler=FakeCompiler(crash=True))
    session, _ = await _paper(ws)
    events = await _start(ws, session.id, autopilot=True)
    assert events[-1].type == "error"
    run = await ws.workflow.latest(session.id)
    assert run.status == WorkflowStatus.FAILED and run.stage("formatting").status == StageStatus.FAILED
    assert (await ws.sessions.get(session.id)).status == SessionStatus.FAILED


async def test_options_default_from_settings(make_workspace):
    ws = make_workspace(workflow_options=WorkflowOptions(autopilot=True, max_revision_rounds=1))
    session, _ = await _paper(ws)
    run = await ws.workflow.start(session.id)
    assert (run.options.autopilot, run.options.max_revision_rounds) == (True, 1)
    await ws.workflow.wait(session.id)
    assert await _pending_keys(ws, session.id) == ["approval.final"]



# ── the chat records what was asked and answered ──────────────

async def test_the_chat_names_the_decisions_asked_and_answered(make_workspace):
    ws = make_workspace()
    session, _ = await _paper(ws)
    await _start(ws, session.id)
    (plan,) = await ws.workflow.decisions(session.id, pending_only=True)
    await _decide(ws, session.id, {plan.key: "approve"})

    messages = await ws.sessions.messages(session.id)
    asked = next(m for m in messages if m.data.get("decision_ids") and m.role.value == "assistant")
    answered = next(m for m in messages if m.content.startswith("Answered"))
    # the chat shows each question with its answer, so both messages point at the stored decision
    assert plan.id in asked.data["decision_ids"] and answered.data["decision_ids"] == [plan.id]
    [stored] = [d for d in await ws.workflow.decisions(session.id) if d.id == plan.id]
    assert (stored.answer, stored.answered_by) == ("approve", "user")
