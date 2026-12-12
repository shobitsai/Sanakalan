"""
review.py — The LLM Council as a workflow check (baseline and final validation)
==================================================================================
Reviews one version and records the result in the validation ledger (family
`review`): passed when every council criterion reaches the pass score,
failed otherwise, skipped when the council could not run.

A version whose words and content rules are identical to a version the
council already reviewed (same content hash, same rubric) reuses that
report: formatting and layout-only settings (columns, font size, spacing)
do not change the verdict. Any change to the words, references or authors
gets a fresh review — a pass is never carried over an edit.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from app.db.models import DocumentVersion
from app.journals import JournalCatalog
from app.review import RUBRIC_VERSION, ReviewCouncil, ReviewInput, ReviewReport, ReviewRepository, content_hash
from app.validation import CheckFamily, LedgerStatus, ValidationLedger, ValidationResult, latest_result
from app.versions import VersionStore
from app.workflow.stages.base import StageContext
from app.workflow.state import WorkflowState, approved_overrides

logger = logging.getLogger(__name__)


@dataclass
class CouncilOutcome:
    report: ReviewReport
    result: ValidationResult
    reused: bool = False

    def state(self) -> dict[str, Any]:
        """What the run keeps (the Revision Agent reads the failed criteria and the report)."""
        return {"report_id": self.report.id, "version_id": self.result.version_id, "overall": self.report.overall,
                "passed": self.report.passed, "available": self.report.available,
                "failed_criteria": [c.id for c in self.report.failed_criteria], "headline": self.report.headline()}


class CouncilCheck:
    def __init__(self, council: ReviewCouncil, reviews: ReviewRepository, ledger: ValidationLedger,
                 journals: JournalCatalog, versions: VersionStore) -> None:
        self._council = council
        self._reviews = reviews
        self._ledger = ledger
        self._journals = journals
        self._versions = versions

    async def run(self, version: DocumentVersion, state: WorkflowState, ctx: StageContext) -> CouncilOutcome:
        manuscript = await self._versions.read_manuscript(version)
        requirements = self._journals.resolve(version.journal_id, version.article_type,
                                              approved_overrides(state) or None)
        earlier = await self._reviews.find_review(ctx.session_id, content_hash(manuscript, requirements),
                                                  RUBRIC_VERSION)
        if earlier is not None:
            ctx.status("LLM Council: the text is unchanged since an earlier review, so that review applies.")
            return CouncilOutcome(earlier, await self._record(earlier, version, ctx, reused=True), reused=True)

        formatting = latest_result(await self._ledger.list_results(version.id), CheckFamily.FORMATTING)
        paper = ReviewInput(
            manuscript=manuscript, requirements=requirements, session_id=ctx.session_id, version_id=version.id,
            run_id=ctx.run_id, formatting_status=formatting.status.value if formatting else None,
            formatting_summary=formatting.summary if formatting else "",
        )
        try:
            report = await self._council.review(paper, ctx.status)
        except Exception as exc:  # the review must never break the run
            logger.exception("LLM Council failed")
            ctx.warning(f"The LLM Council could not review the paper: {exc}")
            report = ReviewReport(
                session_id=ctx.session_id, version_id=version.id, run_id=ctx.run_id, rubric_version=RUBRIC_VERSION,
                content_hash=content_hash(manuscript, requirements), available=False, pass_score=3.0,
                limitations=[f"The council failed: {str(exc)[:200]}"],
            )
        await self._reviews.add_review(report)
        if report.available:
            for note in report.limitations:
                ctx.warning(note)
        return CouncilOutcome(report, await self._record(report, version, ctx))

    async def _record(self, report: ReviewReport, version: DocumentVersion, ctx: StageContext,
                      reused: bool = False) -> ValidationResult:
        if not report.available:
            status = LedgerStatus.SKIPPED
        else:
            status = LedgerStatus.PASSED if report.passed else LedgerStatus.FAILED
        summary = report.headline()
        if reused:
            reviewed = await self._versions.get(report.version_id)
            where = f"V{reviewed.number}" if reviewed else "the version reviewed before"
            summary = (f"Reused the review of {where} — the words and content rules are unchanged "
                       f"(only the layout differs) — {summary}")
        return await self._ledger.add_result(ValidationResult(
            session_id=ctx.session_id, version_id=version.id, check_family=CheckFamily.REVIEW, status=status,
            summary=summary, evidence_ref=report.id,
            details={"report_id": report.id, "overall": report.overall, "reused": reused,
                     "reviewed_version_id": report.version_id,
                     "failed_criteria": [c.id for c in report.failed_criteria],
                     "major_issues": len(report.major_issues), "issues": len(report.issues)},
        ))
