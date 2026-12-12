"""
humanisation.py — [6] Humanisation: opt-in readability pass (HITL-5)
=======================================================================
    off (default)  skipped
    1st call       checked rewrites of the prose paragraphs → one review_diff
                   decision per section (autopilot never accepts: the author's
                   words change only with consent)
    answered       the accepted sections' rewrites are placed exactly → a
                   HUMANISED version (formatting and final validation follow;
                   final validation re-checks the changed text)

A style pass, not a way around AI detectors: citations, numbers, math and
LaTeX are locked and verified, meaning similarity is measured, and the user
sees every change. Many journals ask authors to disclose AI-assisted editing.
"""

from __future__ import annotations

from typing import Any, Optional

from app.db.models import VersionKind
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.humanisation import HumanisationApplyError, Humaniser, HumanisationProposal, PartChange, apply_style
from app.versions import VersionStore
from app.workflow.impact import changed_parts
from app.workflow.models import StageStatus
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState

STYLE_PREFIX = "style:"
ACCEPT, REJECT = "accept", "reject"
DISCLOSURE = "Many journals ask authors to disclose AI-assisted language editing — check your journal's policy."


def _ease(change: PartChange) -> Optional[str]:
    pairs = [(p.ease_before, p.ease_after) for p in change.changed() if p.ease_before is not None
             and p.ease_after is not None]
    if not pairs:
        return None
    before, after = sum(b for b, _ in pairs) / len(pairs), sum(a for _, a in pairs) / len(pairs)
    return f"Reading ease {before:.0f} → {after:.0f} (Flesch; higher is easier, academic prose is often 10–40)."


def _meaning(change: PartChange) -> str:
    measured = [p.similarity for p in change.changed() if p.similarity is not None]
    if not measured:
        return "Meaning similarity was not measured (no embedding model) — read the rewrite closely."
    return f"Meaning similarity at least {min(measured):.3f} for every rewritten paragraph (1 = identical)."


def style_decision(change: PartChange, original: str, stage: str) -> DecisionRequest:
    rewritten = change.changed()
    reason = [f"{len(rewritten)} paragraph(s) rewritten for readability.", *filter(None, [_ease(change)]),
              _meaning(change), "Citations, numbers, math and LaTeX were checked to be unchanged."]
    warnings = [f"¶{p.number}: {p.kept}" for p in change.paragraphs if p.kept]
    return DecisionRequest(
        key=f"{STYLE_PREFIX}{change.part}", stage=stage, kind="review_diff",
        prompt=f"Clearer wording for {change.label}", reason="\n".join(reason),
        options=[DecisionOption(id=ACCEPT, label="Use the clearer wording"),
                 DecisionOption(id=REJECT, label="Keep my text")],
        recommended=ACCEPT, allow_skip=True, autopilot=False,
        context={"part": change.label, "before": change.text(original, rewritten=False),
                 "after": change.text(original, rewritten=True), "reference": "", "warnings": "\n".join(warnings)},
    )


def _original(manuscript, part: str) -> str:
    return manuscript.abstract if part == "abstract" else manuscript.sections[int(part.split(":")[1])].content


class HumanisationStage(Stage):
    name, title = "humanisation", "Humanisation"

    def __init__(self, humaniser: Humaniser, versions: VersionStore) -> None:
        self._humaniser = humaniser
        self._versions = versions

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if not ctx.options.humanisation:
            return StageOutcome(summary="Off for this run.", status=StageStatus.SKIPPED)
        if answers:
            return await self._apply(state, answers, ctx)
        if "applied" in (state.get("humanisation") or {}):  # once per run (a revision round passes here again)
            return StageOutcome(summary="Done earlier in this run.", status=StageStatus.SKIPPED)
        version = await self._versions.get(state["current_version_id"])
        manuscript = await self._versions.read_manuscript(version)
        ctx.status(f"Humanisation: a readability pass over V{version.number}...")
        proposal = await self._humaniser.propose(manuscript, ctx.status)
        if proposal.unavailable:
            return StageOutcome(summary=f"Not run — {proposal.unavailable}", status=StageStatus.SKIPPED)
        plan: dict[str, Any] = {"from_version_id": version.id, **proposal.model_dump(mode="json")}
        changed = proposal.changed_parts()
        kept = sum(1 for c in proposal.parts for p in c.paragraphs if p.kept)
        kept_note = f" {kept} paragraph(s) kept as they were (the rewrite failed the checks)." if kept else ""
        if not changed:
            return StageOutcome(summary=f"No clearer wording to propose.{kept_note}",
                                update={"humanisation": {**plan, "applied": []}})
        paragraphs = sum(len(c.changed()) for c in changed)
        return StageOutcome.ask(
            [style_decision(c, _original(manuscript, c.part), self.name) for c in changed],
            summary=(f"{paragraphs} paragraph(s) in {len(changed)} part(s) rewritten for readability — "
                     f"review each part.{kept_note}"),
            update={"humanisation": plan})

    async def _apply(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        plan = dict(state.get("humanisation") or {})
        proposal = HumanisationProposal.model_validate({k: plan[k] for k in ("parts",) if k in plan})
        accepted = [c for c in proposal.changed_parts() if answers.get(f"{STYLE_PREFIX}{c.part}") == ACCEPT]
        if not accepted:
            return StageOutcome(summary="You kept your wording — nothing changed.",
                                update={"humanisation": {**plan, "applied": []}})
        version = await self._versions.get(state["current_version_id"])
        manuscript = await self._versions.read_manuscript(version)
        try:
            styled = apply_style(manuscript, accepted)
        except HumanisationApplyError as exc:
            ctx.warning(f"The accepted rewrites could not be applied: {exc}")
            return StageOutcome(summary=f"No change — the accepted rewrites could not be applied ({exc}).",
                                status=StageStatus.FAILED, update={"humanisation": {**plan, "applied": []}})
        labels = ", ".join(c.label for c in accepted)
        new = await self._versions.create(
            ctx.session_id, VersionKind.HUMANISED, version.journal_id, version.article_type, styled,
            parent_id=version.id, created_by_stage=self.name, changed_sections=changed_parts(manuscript, styled),
            summary=f"Clearer wording, with your approval, in {labels}. {DISCLOSURE}",
        )
        paragraphs = sum(len(c.changed()) for c in accepted)
        return StageOutcome(
            summary=f"V{new.number}: clearer wording in {paragraphs} paragraph(s) of {labels}. {DISCLOSURE}",
            version_id=new.id,
            update={"current_version_id": new.id,
                    "humanisation": {**plan, "applied": [c.part for c in accepted], "version_id": new.id}})
