"""The LLM Council inside the workflow: baseline review, reuse at final validation, failing criteria."""

from app.review import CouncilSettings, LLMReviewCouncil
from app.validation import CheckFamily, LedgerStatus
from app.workflow.models import StageStatus
from tests.samples import PAPER
from tests.stubs import FakeReviewerModel, council_cross, council_review


def _council(scores=None, issues=()):
    reviewers = [FakeReviewerModel(name, IndependentReview=council_review(scores, issues=issues),
                                   CrossReview=council_cross()) for name in ("a", "b")]
    return LLMReviewCouncil(reviewers, None, CouncilSettings()), reviewers


async def _run_to_the_end(ws, session_id):
    await ws.workflow.start(session_id)
    await ws.workflow.wait(session_id)
    pending = await ws.workflow.decisions(session_id, pending_only=True)
    await ws.workflow.decide(session_id, {d.id: "approve" for d in pending})  # the plan
    await ws.workflow.wait(session_id)
    return await ws.workflow.latest(session_id)


async def test_the_baseline_is_reviewed_and_an_unchanged_text_is_not_reviewed_again(make_workspace):
    council, reviewers = _council(issues=[{"severity": "minor", "criterion": "results", "section": "3 Results",
                                           "problem": "One word of results.", "suggestion": "Report numbers."}])
    ws = make_workspace(council=council)
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)

    run = await _run_to_the_end(ws, session.id)
    assert [d.key for d in await ws.workflow.decisions(session.id, pending_only=True)] == ["approval.final"]
    baseline = run.stage("baseline")
    assert baseline.status == StageStatus.COMPLETED
    assert baseline.summary.startswith("Plagiarism: not run") and "· Council review: 4.0/5" in baseline.summary

    [report] = await ws.reviews.reviews(session.id)
    assert (report.version_id, report.run_id, report.overall, report.passed) == (original.id, run.id, 4.0, True)
    # both reviewers raised it; with no synthesis model nothing is merged
    assert [(i.id, i.section, i.raised_by) for i in report.issues] == [("I1", "Results", ["A"]), ("I2", "Results", ["B"])]
    [review] = [r for r in await ws.workflow.ledger(session.id, original.id) if r.check_family == CheckFamily.REVIEW]
    assert (review.status, review.evidence_ref, review.details["failed_criteria"]) == (LedgerStatus.PASSED, report.id, [])

    # formatting changed only the layout: final validation reuses the review instead of asking the models again
    candidate = run.stage("formatting").version_id
    [final] = [r for r in await ws.workflow.ledger(session.id, candidate) if r.check_family == CheckFamily.REVIEW]
    assert final.status == LedgerStatus.PASSED and final.summary.startswith(f"Reused the review of V{original.number}")
    assert final.details["reviewed_version_id"] == original.id
    assert [len(r.asked("IndependentReview")) for r in reviewers] == [1, 1]
    assert await ws.reviews.review(session.id, report.id) == report


async def test_failing_criteria_stop_the_run_at_final_validation(make_workspace):
    council, _ = _council({"reproducibility": 1, "literature": 2})
    ws = make_workspace(council=council)
    session = await ws.sessions.create(journal_id="generic")
    await ws.intake.add_text(session.id, PAPER)

    run = await _run_to_the_end(ws, session.id)
    [escalation] = await ws.workflow.decisions(session.id, pending_only=True)
    assert escalation.key == "final.escalate"  # no Revision Agent yet (Phase 5): the user decides
    assert "Council review: reused the review of V1" in escalation.reason and "3.5/5" in escalation.reason
    assert "literature and citations (2.0)" in escalation.reason and "reproducibility (1.0)" in escalation.reason
    assert "Council review failed" in run.stage("final_validation").summary
