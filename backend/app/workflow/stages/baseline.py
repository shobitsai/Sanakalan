"""
baseline.py — [4] Baseline analysis of the paper as uploaded
===============================================================
* Plagiarism / novelty check through the SimilarityEngine port. Every
  flagged passage becomes a decision for the user (HITL-3: rewrite / cite /
  retain) — an integrity call autopilot never makes.
* LLM Council review: placeholder until Phase 4 (recorded as skipped).

Both results go to the validation ledger of the version that was checked.
"""

from __future__ import annotations

from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.similarity import SimilarityEngine, SimilarityFinding, SimilarityReport
from app.validation import CheckFamily, LedgerStatus, ValidationLedger, ValidationResult
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState

FINDING_PREFIX = "finding:"
REWRITE, CITE, RETAIN = "rewrite", "cite", "retain"
COUNCIL_PENDING = "LLM Council review arrives in Phase 4."


def similarity_result(session_id: str, version_id: str, report: SimilarityReport) -> ValidationResult:
    if not report.available:
        status, summary = LedgerStatus.SKIPPED, " ".join(report.limitations) or "Not run."
    elif report.flagged:
        status, summary = LedgerStatus.FAILED, f"{len(report.flagged)} passage(s) need a decision."
    else:
        status, summary = LedgerStatus.PASSED, "No passage needs attention."
    index = report.similarity_index
    return ValidationResult(
        session_id=session_id, version_id=version_id, check_family=CheckFamily.SIMILARITY, status=status,
        summary=summary, details={"engine": report.engine, "similarity_index": index, "findings": len(report.findings)},
    )


def finding_decision(finding: SimilarityFinding, stage: str) -> DecisionRequest:
    recommended = CITE if finding.label == "cited_too_close" else REWRITE
    return DecisionRequest(
        key=f"{FINDING_PREFIX}{finding.id}", stage=stage, kind="choice",
        prompt=f"{finding.part}: {finding.score:.0%} similar to “{finding.source_title}” ({finding.method}).",
        reason=finding.text,
        options=[DecisionOption(id=REWRITE, label="Rewrite it in my own words"),
                 DecisionOption(id=CITE, label="Cite the source"),
                 DecisionOption(id=RETAIN, label="Keep it (my own earlier work / common phrasing)")],
        recommended=recommended, autopilot=False,
    )


class BaselineStage(Stage):
    name, title = "baseline", "Baseline analysis"
    implemented, phase = False, 4

    def __init__(self, versions: VersionStore, similarity: SimilarityEngine, ledger: ValidationLedger) -> None:
        self._versions = versions
        self._similarity = similarity
        self._ledger = ledger

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if answers:  # HITL-3 answered: keep the decisions for the Revision Agent
            decisions = {key.removeprefix(FINDING_PREFIX): value for key, value in answers.items()}
            return StageOutcome(summary=f"Recorded your decision on {len(decisions)} flagged passage(s). "
                                        + COUNCIL_PENDING, update={"finding_decisions": decisions})

        version = await self._versions.get(state["current_version_id"])
        ctx.status("Checking the paper for plagiarism / overlap with published work...")
        report = await self._similarity.check(await self._versions.read_manuscript(version), version.id)
        await self._ledger.add_result(similarity_result(ctx.session_id, version.id, report))
        await self._ledger.add_result(ValidationResult(
            session_id=ctx.session_id, version_id=version.id, check_family=CheckFamily.REVIEW,
            status=LedgerStatus.SKIPPED, summary=COUNCIL_PENDING,
        ))
        update = {"similarity": report.model_dump(mode="json")}
        if report.flagged:
            return StageOutcome.ask([finding_decision(f, self.name) for f in report.flagged],
                                    summary=f"{len(report.flagged)} passage(s) need your decision.", update=update)
        plagiarism = ("not run — " + " ".join(report.limitations)) if not report.available else "nothing flagged."
        return StageOutcome(summary=f"Plagiarism check: {plagiarism} {COUNCIL_PENDING}", update=update)
