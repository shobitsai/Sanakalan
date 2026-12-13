"""
final_validation.py — [8] Every check family on the exact candidate version
==============================================================================
Each family's result for THIS version is looked up in the ledger; one that is
missing is produced now — re-using earlier work only where impact analysis
(app/workflow/impact.py) proves the change could not affect it:

    formatting   checked on the exact version (it judges the compiled LaTeX)
    similarity   the parts whose wording changed since the last checked
                 version are re-checked; findings in unchanged text that the
                 author did not keep stay open; no wording change → carried
    review       reused only when the words and content rules are identical
                 (layout-only changes); any edit gets a fresh council review

A pass is never carried over a change that could affect it. Then:

    all pass                       → approval
    fails, revision rounds left    → back to revision (bounded loop)
    fails, no rounds left          → HITL-6: accept with the open issues, or stop

Accept/revert rule: when the run revised the paper and the council scores
the candidate clearly lower than the paper before the revision (or the paper
passed the review before the revision and fails it now), the user is asked whether to keep the revised text or undo the revision (it then goes
back through formatting from the text before the revision).
"""

from __future__ import annotations

import logging
from typing import Optional

from app.db.models import DocumentVersion
from app.documents import Manuscript
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.formatting import LatexCompiler
from app.journals import JournalCatalog
from app.similarity import FlaggedSource, SimilarityEngine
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
from app.workflow.impact import impact
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.stages.baseline import RETAIN, council_line, similarity_result
from app.workflow.stages.formatting import formatting_result
from app.workflow.stages.review import CouncilCheck
from app.workflow.state import STOP, WorkflowState, approved_overrides, options_of

KEY = "final.escalate"
ACCEPT, STOP_OPTION, REVERT = "accept", "stop", "revert"
logger = logging.getLogger(__name__)
_LABEL = {LedgerStatus.PASSED: "passed", LedgerStatus.FAILED: "failed", LedgerStatus.SKIPPED: "not run"}
# how each check family is named in summaries (the keys stay the ledger's family names)
_NAME = {"formatting": "Formatting", "similarity": "Plagiarism", "review": "Council review"}


class FinalValidationStage(Stage):
    name, title = "final_validation", "Final validation"
    implemented, phase = True, 7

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
        overview = " · ".join(f"{_NAME.get(name, name)} {_LABEL[r.status]}{_how(r)}" for name, r in families.items())
        verdict = {"version_id": version.id, "passed": passed,
                   "families": {name: {"status": r.status.value, "summary": r.summary, "how": _how(r).strip(" ()")}
                                for name, r in families.items()}}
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
        issues = "; ".join(_failed(name, r) for name, r in families.items() if r.status == LedgerStatus.FAILED)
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
        issues = "; ".join(_failed(name, r) for name, r in families.items() if r.status == LedgerStatus.FAILED)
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
        """Plagiarism on the candidate: only the parts whose wording changed since the last version that was
        actually checked are sent to the engine; open findings in unchanged text carry over."""
        manuscript = await self._versions.read_manuscript(version)
        earlier = await self._last_checked(version, CheckFamily.SIMILARITY)
        if earlier is None or earlier[1].status == LedgerStatus.SKIPPED or (
                earlier[1].status == LedgerStatus.FAILED and "flagged" not in earlier[1].details):
            report = await self._similarity.check(manuscript, version.id)  # nothing reliable to build on
            return await self._ledger.add_result(similarity_result(ctx.session_id, version.id, report))

        checked_version, checked = earlier
        change = impact(await self._versions.read_manuscript(checked_version), manuscript,
                        same_template=_same_template(checked_version, version))
        decisions = state.get("finding_decisions") or {}
        text = _plain(_full_text(manuscript))
        still_open = [f for f in checked.details.get("flagged", [])
                      if decisions.get(f["id"]) != RETAIN and _plain(f["text"]) in text]
        base = {"reused_from": checked_version.id, "reused_from_number": checked_version.number,
                "impact": change.describe()}
        if not change.wording:
            status = LedgerStatus.FAILED if still_open else LedgerStatus.PASSED
            summary = (f"No wording changed since V{checked_version.number}'s check — "
                       + (f"{len(still_open)} earlier passage(s) still need a decision." if still_open
                          else "nothing is open."))
            return await self._ledger.add_result(ValidationResult(
                session_id=ctx.session_id, version_id=version.id, check_family=CheckFamily.SIMILARITY,
                status=status, summary=summary, details={**checked.details, **base, "flagged": still_open}))

        ctx.status(f"Plagiarism: re-checking only what changed since V{checked_version.number} "
                   f"({change.describe()})...")
        report = await self._similarity.check(manuscript, version.id, list(change.wording))
        report = await self._compare_with_flagged_sources(report, manuscript, version, change.wording, checked,
                                                          decisions)
        partial = similarity_result(ctx.session_id, version.id, report)
        if not report.available:
            return await self._ledger.add_result(partial.model_copy(update={"details": {**partial.details, **base}}))
        flagged = partial.details["flagged"] + still_open
        status = LedgerStatus.FAILED if flagged else LedgerStatus.PASSED
        summary = (f"Re-checked the changed parts ({len(change.wording)}) since V{checked_version.number}: "
                   f"{len(report.flagged)} new passage(s) flagged"
                   + (f", {len(still_open)} earlier one(s) still open." if still_open else "."))
        return await self._ledger.add_result(partial.model_copy(update={
            "status": status, "summary": summary,
            "details": {**partial.details, **base, "checked_parts": list(change.wording), "flagged": flagged,
                        # the sources the changed parts were also compared with directly (see below)
                        "earlier_sources": sorted({f["source_title"] for f in checked.details.get("flagged", [])
                                                   if f.get("source_title") and decisions.get(f["id"]) != RETAIN})}}))

    async def _compare_with_flagged_sources(self, report, manuscript, version, wording, checked, decisions):
        """Searching again may not find the source of a reworded copy: compare the changed parts directly with
        every source flagged at the last check (except passages the author chose to keep)."""
        sources = [FlaggedSource(title=f["source_title"], url=f.get("source_url"), text=f.get("source_text", ""))
                   for f in checked.details.get("flagged", [])
                   if f.get("source_title") and decisions.get(f["id"]) != RETAIN]
        if not sources:
            return report
        try:
            direct = await self._similarity.compare(manuscript, version.id, list(wording), sources)
        except Exception as exc:  # noqa: BLE001 — the search result still stands; say what was not done
            logger.warning("Re-check against the earlier sources failed: %s", exc)
            return report.model_copy(update={"limitations": [
                *report.limitations, f"Could not compare the changes with the earlier sources ({exc})."]})
        known = {f.text for f in report.findings}
        added = [f for f in direct if f.text not in known]
        if not added:
            return report
        if not report.available:  # the search failed, but the direct comparison found something
            return report.model_copy(update={"available": True, "findings": added, "limitations": [
                *report.limitations, "Only compared with the sources flagged before."]})
        return report.model_copy(update={"findings": [*report.findings, *added]})

    async def _last_checked(
        self, version: DocumentVersion, family: CheckFamily
    ) -> Optional[tuple[DocumentVersion, ValidationResult]]:
        """The nearest earlier version (following parents) with a result of `family`, and that result."""
        seen: set[str] = set()
        parent_id = version.parent_id
        while parent_id and parent_id not in seen:
            seen.add(parent_id)
            parent = await self._versions.get(parent_id)
            if parent is None:
                return None
            found = latest_result(await self._ledger.list_results(parent.id), family)
            if found is not None:
                return parent, found
            parent_id = parent.parent_id
        return None


def _failed(name: str, result: ValidationResult) -> str:
    """'Plagiarism: 2 passage(s) need a decision.' / 'Council review: 2.8/5 — …' — a failed family, for reasons."""
    return council_line(result.summary) if name == "review" else f"{_NAME.get(name, name)}: {result.summary}"


def _how(result: ValidationResult) -> str:
    """' (reused from V3)' / ' (re-checked 2 changed parts)' — how a result was reached, for summaries."""
    details = result.details or {}
    if details.get("checked_parts"):
        return f" (re-checked {len(details['checked_parts'])} changed part(s))"
    if details.get("reused_from_number"):
        return f" (carried from V{details['reused_from_number']} — no wording changed)"
    if details.get("reused"):
        return " (reused — only the layout changed)"
    return ""


def _same_template(a: DocumentVersion, b: DocumentVersion) -> bool:
    return (a.journal_id, a.article_type) == (b.journal_id, b.article_type)


def _full_text(m: Manuscript) -> str:
    return "\n".join([m.title, m.abstract, " ".join(m.keywords), *(s.content for s in m.sections), *m.references])


def _plain(text: str) -> str:
    return " ".join(text.split()).casefold()

