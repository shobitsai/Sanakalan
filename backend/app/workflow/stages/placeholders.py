"""
placeholders.py — Stages not built yet: they pass the paper through unchanged
================================================================================
Registered like any other stage, so the run, its timeline and the routing
(final validation → revision loop) already have their final shape. Each is
replaced by a real implementation in its phase.
"""

from __future__ import annotations

from app.decisions import DecisionAnswers
from app.workflow.models import StageStatus
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState


class RevisionStage(Stage):
    """[5] Targeted edits for failed criteria and flagged passages (Phase 5: RevisionPlan, HITL-4 diff review)."""

    name, title = "revision", "Revision"
    implemented, phase = False, 5

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        decided = len(state.get("finding_decisions") or {})
        summary = "No changes — the Revision Agent arrives in Phase 5."
        if decided:
            summary += f" Your {decided} plagiarism decision(s) are kept for it."
        return StageOutcome(summary=summary, status=StageStatus.SKIPPED)


class HumanisationStage(Stage):
    """[6] Opt-in readability pass with meaning-preservation checks (Phase 6, HITL-5)."""

    name, title = "humanisation", "Humanisation"
    implemented, phase = False, 6

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if not ctx.options.humanisation:
            return StageOutcome(summary="Off for this run.", status=StageStatus.SKIPPED)
        return StageOutcome(summary="No changes — the humanisation pass arrives in Phase 6.", status=StageStatus.SKIPPED)
