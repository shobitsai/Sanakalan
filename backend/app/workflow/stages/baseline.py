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
    summary = " ".join(x for x in (summary, _estimate(report), report.summary) if x)
    index = report.similarity_index
    return ValidationResult(
        session_id=session_id, version_id=version_id, check_family=CheckFamily.SIMILARITY, status=status,
        summary=summary, details={"engine": report.engine, "similarity_index": index, "findings": len(report.findings),
                                  "plagiarism_percent": report.plagiarism_percent,
                                  # what final validation needs to know which findings are still open later
                                  # (and the source, so a re-check can compare a rewritten passage with it directly)
                                  "flagged": [{"id": f.id, "part": f.part, "text": f.text, "source_title": f.source_title,
                                               "source_url": f.source_url, "source_text": f.source_text[:2000],
                                               "score": f.score, "method": f.method, "label": f.label}
                                              for f in report.flagged],
                                  # the plagiarism report: the verdict, what was searched and compared, what was not
                                  "available": report.available, "verdict": report.summary,
                                  "limitations": report.limitations,
                                  "sources": [s.model_dump() for s in report.sources],
                                  "sources_searched": report.sources_searched,
                                  "sentences_checked": report.sentences_checked},
    )


def _estimate(report: SimilarityReport) -> str:
    return f"Plagiarism estimate {report.plagiarism_percent:g}%." if report.plagiarism_percent is not None else ""


def _plagiarism_line(report: SimilarityReport) -> str:
    """'Plagiarism: 1 passage flagged — needs your decision (estimate 1.5%)' — the baseline's plagiarism half."""
    if not report.available:
        return "Plagiarism: not run — " + (" ".join(report.limitations) or "no engine is configured.")
    n = len(report.flagged)
    found = (f"{n} passage{'s' if n != 1 else ''} flagged — needs your decision" if n else "nothing flagged")
    estimate = f" (estimate {report.plagiarism_percent:g}%)" if report.plagiarism_percent is not None else ""
    return f"Plagiarism: {found}{estimate}"


def council_line(headline: str) -> str:
    """'Council review: 3.3/5 — …' — the baseline's review half (headline: 'Council score 3.3/5 — …')."""
    if headline.startswith("Council score "):
        return "Council review: " + headline.removeprefix("Council score ")
    return "Council review: " + (headline[:1].lower() + headline[1:] if headline else "not run.")


def baseline_summary(plagiarism: str, review_headline: str) -> str:
    return f"{plagiarism} · {council_line(review_headline)}"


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
            n = len(decisions)
            return StageOutcome(summary=baseline_summary(
                                    f"Plagiarism: your decision recorded for {n} flagged passage{'s' if n != 1 else ''}",
                                    review),
                                update={"finding_decisions": decisions})

        version = await self._versions.get(state["current_version_id"])
        ctx.status("Checking for plagiarism and running the council review (both at once)...")
        report, council = await asyncio.gather(
            self._similarity.check(await self._versions.read_manuscript(version), version.id),
            self._council.run(version, state, ctx),
        )
        await self._ledger.add_result(similarity_result(ctx.session_id, version.id, report))
        review = council.report.headline()
        update = {"similarity": report.model_dump(mode="json"), "review": council.state()}
        if report.flagged:
            return StageOutcome.ask([finding_decision(f, self.name) for f in report.flagged],
                                    summary=baseline_summary(_plagiarism_line(report), review),
                                    update=update)
        return StageOutcome(summary=baseline_summary(_plagiarism_line(report), review), update=update)
