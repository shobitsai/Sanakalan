"""
final_validation.py — [8] Every check family on the exact candidate version
==============================================================================
Results are looked up in the ledger for THIS version only; a family with no
result yet is run now and recorded. Then:

    all pass                       → approval
    fails, revision rounds left    → back to revision (bounded loop)
    fails, no rounds left          → HITL-6: accept with the open issues, or stop

Until the Revision Agent exists (Phase 5) a revision round cannot change
anything, so a failure escalates straight away.
"""

from __future__ import annotations

from typing import Optional

from app.db.models import DocumentVersion
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.formatting import LatexCompiler
from app.journals import JournalCatalog
from app.similarity import SimilarityEngine
from app.validation import (
    CheckFamily,
    FormattingValidator,
    LedgerStatus,
    ValidationLedger,
    ValidationResult,
    ValidationSubject,
    latest_result,
)
from app.versions import TEX, VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.stages.baseline import COUNCIL_PENDING, similarity_result
from app.workflow.stages.formatting import formatting_result
from app.workflow.state import STOP, WorkflowState, approved_overrides, options_of

KEY = "final.escalate"
ACCEPT, STOP_OPTION = "accept", "stop"
_LABEL = {LedgerStatus.PASSED: "passed", LedgerStatus.FAILED: "failed", LedgerStatus.SKIPPED: "not run"}


class FinalValidationStage(Stage):
    name, title = "final_validation", "Final validation"
    implemented, phase = False, 7  # formatting + similarity today; council score and impact analysis in Phases 4 and 7

    def __init__(
        self,
        versions: VersionStore,
        journals: JournalCatalog,
        compiler: LatexCompiler,
        validator: FormattingValidator,
        similarity: SimilarityEngine,
        ledger: ValidationLedger,
        revision_available: bool,
    ) -> None:
        self._versions = versions
        self._journals = journals
        self._compiler = compiler
        self._validator = validator
        self._similarity = similarity
        self._ledger = ledger
        self._revision_available = revision_available

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if answers:
            if answers.get(KEY) == ACCEPT:
                return StageOutcome(summary="You accepted the open issues — on to final approval.",
                                    update={"accepted_with_issues": True})
            return StageOutcome(summary="Stopped: the final checks did not pass.", goto=STOP,
                                update={"outcome": "Stopped after final validation — fix the issues in the chat "
                                                   "or the LaTeX editor, then run the workflow again."})

        version = await self._versions.get(state["current_version_id"])
        ctx.status(f"Checking V{version.number} against every check family...")
        results = await self._ledger.list_results(version.id)  # this exact version only
        formatting = latest_result(results, CheckFamily.FORMATTING) or await self._validate(version, state, ctx)
        similarity = latest_result(results, CheckFamily.SIMILARITY) or await self._similarity_check(version, state, ctx)
        review = latest_result(results, CheckFamily.REVIEW) or await self._ledger.add_result(ValidationResult(
            session_id=ctx.session_id, version_id=version.id, check_family=CheckFamily.REVIEW,
            status=LedgerStatus.SKIPPED, summary=COUNCIL_PENDING,
        ))
        families = {r.check_family.value: r for r in (formatting, similarity, review)}
        passed = all(r.status != LedgerStatus.FAILED for r in families.values())
        overview = ", ".join(f"{name} {_LABEL[r.status]}" for name, r in families.items())
        verdict = {"version_id": version.id, "passed": passed,
                   "families": {name: {"status": r.status.value, "summary": r.summary} for name, r in families.items()}}
        if passed:
            return StageOutcome(summary=f"V{version.number}: {overview}.", update={"final_check": verdict})

        rounds, max_rounds = state.get("revision_rounds", 0), options_of(state).max_revision_rounds
        if self._revision_available and rounds < max_rounds:
            return StageOutcome(summary=f"V{version.number}: {overview} — revision round {rounds + 1} of {max_rounds}.",
                                goto="revision", update={"final_check": verdict, "revision_rounds": rounds + 1})
        issues = "; ".join(f"{name}: {r.summary}" for name, r in families.items() if r.status == LedgerStatus.FAILED)
        return StageOutcome.ask([DecisionRequest(
            key=KEY, stage=self.name, kind="choice",
            prompt=f"V{version.number} still has issues. How do you want to continue?",
            reason=issues,
            options=[DecisionOption(id=ACCEPT, label="Accept with these issues",
                                    description="Go on to final approval; the issues stay recorded."),
                     DecisionOption(id=STOP_OPTION, label="Stop and fix them myself",
                                    description="Edit in the chat or the LaTeX editor, then run the workflow again.")],
            allow_skip=False, autopilot=False,
        )], summary=f"V{version.number}: {overview}.", update={"final_check": verdict})

    async def _validate(self, version: DocumentVersion, state: WorkflowState, ctx: StageContext) -> ValidationResult:
        """Formatting checks for a version that has none recorded (compile its LaTeX and validate it)."""
        latex = await self._versions.read_text(version, TEX)
        if latex is None:
            return await self._ledger.add_result(ValidationResult(
                session_id=ctx.session_id, version_id=version.id, check_family=CheckFamily.FORMATTING,
                status=LedgerStatus.FAILED, summary="This version has not been formatted yet.",
            ))
        requirements = self._journals.resolve(version.journal_id, version.article_type,
                                              approved_overrides(state) or None)
        build = await self._compiler.compile(latex, requirements.template.engine)
        manuscript = await self._versions.read_manuscript(version)
        report = self._validator.validate(ValidationSubject(manuscript, requirements, latex, build, version.id))
        return await self._ledger.add_result(formatting_result(ctx.session_id, version.id, report, None))

    async def _similarity_check(self, version: DocumentVersion, state: WorkflowState, ctx: StageContext) -> ValidationResult:
        """Re-check only the parts that changed since the run's starting version."""
        changed: Optional[list[str]] = version.changed_sections or None
        report = await self._similarity.check(await self._versions.read_manuscript(version), version.id, changed)
        return await self._ledger.add_result(similarity_result(ctx.session_id, version.id, report))
