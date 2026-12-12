"""
final_validation.py — [8] Every check family on the exact candidate version
==============================================================================
Results are looked up in the ledger for THIS version only; a family with no
result yet is run now and recorded. Then:

    all pass                       → approval
    fails, revision rounds left    → back to revision (bounded loop)
    fails, no rounds left          → HITL-6: accept with the open issues, or stop

Accept/revert rule: when the run revised the paper and the council scores
the candidate clearly lower than the paper before the revision (or the paper
passed the review before the revision and fails it now), the user is asked whether to keep the revised text or undo the revision (it then goes
back through formatting from the text before the revision).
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
from app.workflow.stages.baseline import similarity_result
from app.workflow.stages.formatting import formatting_result
from app.workflow.stages.review import CouncilCheck
from app.workflow.state import STOP, WorkflowState, approved_overrides, options_of

KEY = "final.escalate"
ACCEPT, STOP_OPTION, REVERT = "accept", "stop", "revert"
_LABEL = {LedgerStatus.PASSED: "passed", LedgerStatus.FAILED: "failed", LedgerStatus.SKIPPED: "not run"}


class FinalValidationStage(Stage):
    name, title = "final_validation", "Final validation"
    implemented, phase = False, 7  # formatting + similarity + council today; impact analysis in Phase 7

    def __init__(
        self,
        versions: VersionStore,
        journals: JournalCatalog,
        compiler: LatexCompiler,
        validator: FormattingValidator,
        similarity: SimilarityEngine,
        ledger: ValidationLedger,
        council: CouncilCheck,
        revision_available: bool,
        revert_drop: float = 0.25,
    ) -> None:
        self._versions = versions
        self._journals = journals
        self._compiler = compiler
        self._validator = validator
        self._similarity = similarity
        self._ledger = ledger
        self._council = council
        self._revision_available = revision_available
        self._revert_drop = revert_drop

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if answers:
            if answers.get(KEY) == REVERT:
                revision = dict(state.get("revision") or {})
                back = revision.get("origin_version_id")
                revision.update(version_id=None, reverted=True)
                return StageOutcome(summary="You undid the revision — formatting the text from before it again.",
                                    goto="formatting", update={
                                        "current_version_id": back, "revision": revision,
                                        "revision_rounds": options_of(state).max_revision_rounds})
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
        review = latest_result(results, CheckFamily.REVIEW) or (await self._council.run(version, state, ctx)).result
        families = {r.check_family.value: r for r in (formatting, similarity, review)}
        passed = all(r.status != LedgerStatus.FAILED for r in families.values())
        overview = ", ".join(f"{name} {_LABEL[r.status]}" for name, r in families.items())
        verdict = {"version_id": version.id, "passed": passed,
                   "families": {name: {"status": r.status.value, "summary": r.summary} for name, r in families.items()}}
        drop = self._score_drop(state, review)
        if drop is not None:
            return self._ask_keep_or_revert(version, overview, verdict, passed, drop, families)
        if passed:
            return StageOutcome(summary=f"V{version.number}: {overview}.", update={"final_check": verdict})

        rounds, max_rounds = state.get("revision_rounds", 0), options_of(state).max_revision_rounds
        # another revision round only helps with content findings, and only if the last round changed the text
        content_failed = any(families[f.value].status == LedgerStatus.FAILED
                             for f in (CheckFamily.REVIEW, CheckFamily.SIMILARITY))
        last_round_changed = bool((state.get("revision") or {}).get("applied"))
        if self._revision_available and content_failed and last_round_changed and rounds < max_rounds:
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

    def _score_drop(self, state: WorkflowState, review: ValidationResult) -> Optional[tuple[float, float]]:
        """(score before the revision, score now) when this run's revision made the council's verdict worse:
        the score fell clearly, or a paper that passed the review before the revision fails it now."""
        revision = state.get("revision") or {}
        if not revision.get("revised") or revision.get("reverted"):
            return None
        baseline = state.get("review") or {}
        before, now = baseline.get("overall"), (review.details or {}).get("overall")
        if before is None or now is None:
            return None
        newly_failing = bool(baseline.get("passed")) and review.status == LedgerStatus.FAILED and now < before
        if now > before - self._revert_drop and not newly_failing:
            return None
        return float(before), float(now)

    def _ask_keep_or_revert(self, version: DocumentVersion, overview: str, verdict: dict, passed: bool,
                            drop: tuple[float, float], families: dict[str, ValidationResult]) -> StageOutcome:
        before, now = drop
        keep = (DecisionOption(id=ACCEPT, label="Keep the revised text",
                               description="Go on to final approval with the revised version.") if passed else
                DecisionOption(id=ACCEPT, label="Keep it and accept the issues",
                               description="Go on to final approval; the issues stay recorded."))
        options = [keep, DecisionOption(id=REVERT, label="Undo the revision",
                                        description="Go back to the text before the revision (it is formatted again).")]
        if not passed:
            options.append(DecisionOption(id=STOP_OPTION, label="Stop and fix them myself",
                                          description="Edit in the chat or the LaTeX editor, then run the workflow again."))
        issues = "; ".join(f"{name}: {r.summary}" for name, r in families.items() if r.status == LedgerStatus.FAILED)
        return StageOutcome.ask([DecisionRequest(
            key=KEY, stage=self.name, kind="choice",
            prompt=(f"The council scores the revised V{version.number} {now:.1f}/5 — lower than {before:.1f} before "
                    "the revision. Keep the revised text or undo the revision?"),
            reason=issues, options=options, allow_skip=False, autopilot=False,
        )], summary=f"V{version.number}: {overview} — the revision lowered the council score.",
            update={"final_check": verdict})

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
