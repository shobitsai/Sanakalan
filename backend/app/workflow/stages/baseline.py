"""
baseline.py — [4] Baseline analysis of the paper as uploaded
===============================================================
Two checks of the paper as uploaded, run at the same time:

* Plagiarism / novelty check through the SimilarityEngine port. Every
  flagged passage becomes a decision for the user (HITL-3: rewrite / cite /
  retain) — an integrity call autopilot never makes.
* LLM Council review: independent reviews → cross-review → synthesis. Its
  report (failed criteria, issues by section) is what the Revision Agent
  works from; it asks the user nothing.

Both results go to the validation ledger of the version that was checked.
"""

from __future__ import annotations

import asyncio

from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.similarity import SimilarityEngine, SimilarityFinding, SimilarityReport
from app.validation import CheckFamily, LedgerStatus, ValidationLedger, ValidationResult
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.stages.review import CouncilCheck
from app.workflow.state import WorkflowState

FINDING_PREFIX = "finding:"
REWRITE, CITE, RETAIN = "rewrite", "cite", "retain"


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
        summary=summary, details={"engine": report.engine, "similarity_index": index, "findings": len(report.findings),
                                  # what final validation needs to know which findings are still open later
                                  "flagged": [{"id": f.id, "part": f.part, "text": f.text} for f in report.flagged]},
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

    def __init__(self, versions: VersionStore, similarity: SimilarityEngine, ledger: ValidationLedger,
                 council: CouncilCheck) -> None:
        self._versions = versions
        self._similarity = similarity
        self._ledger = ledger
        self._council = council

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        review = (state.get("review") or {}).get("headline", "")
        if answers:  # HITL-3 answered: keep the decisions for the Revision Agent
            decisions = {key.removeprefix(FINDING_PREFIX): value for key, value in answers.items()}
            return StageOutcome(summary=f"Recorded your decision on {len(decisions)} flagged passage(s). {review}",
                                update={"finding_decisions": decisions})

        version = await self._versions.get(state["current_version_id"])
        ctx.status("Checking the paper for plagiarism / overlap with published work...")
        report, council = await asyncio.gather(
            self._similarity.check(await self._versions.read_manuscript(version), version.id),
            self._council.run(version, state, ctx),
        )
        await self._ledger.add_result(similarity_result(ctx.session_id, version.id, report))
        review = council.report.headline()
        update = {"similarity": report.model_dump(mode="json"), "review": council.state()}
        if report.flagged:
            return StageOutcome.ask([finding_decision(f, self.name) for f in report.flagged],
                                    summary=f"{len(report.flagged)} passage(s) need your decision. {review}",
                                    update=update)
        plagiarism = ("not run — " + " ".join(report.limitations)) if not report.available else "nothing flagged."
        return StageOutcome(summary=f"Plagiarism check: {plagiarism} {review}", update=update)
