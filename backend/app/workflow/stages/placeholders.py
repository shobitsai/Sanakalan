"""
placeholders.py — Stages not built yet: they pass the paper through unchanged
================================================================================
Registered like any other stage, so the run and its timeline already have
their final shape. Each is replaced by a real implementation in its phase.
"""

from __future__ import annotations

from app.decisions import DecisionAnswers
from app.workflow.models import StageStatus
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState


class HumanisationStage(Stage):
    """[6] Opt-in readability pass with meaning-preservation checks (Phase 6, HITL-5)."""

    name, title = "humanisation", "Humanisation"
    implemented, phase = False, 6

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if not ctx.options.humanisation:
            return StageOutcome(summary="Off for this run.", status=StageStatus.SKIPPED)
        return StageOutcome(summary="No changes — the humanisation pass arrives in Phase 6.", status=StageStatus.SKIPPED)
