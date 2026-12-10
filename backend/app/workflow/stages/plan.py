"""
plan.py — [3] What this run will do, approved by the user (HITL-2)
=====================================================================
Lists the stages that will run (and which are still placeholders) and asks
for approval. Autopilot may approve the plan on the user's behalf.
"""

from __future__ import annotations

from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.workflow.models import StageRecord, WorkflowOptions
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import STOP, WorkflowState

APPROVE, STOP_OPTION = "approve", "stop"
KEY = "plan.approve"
_ALWAYS_DONE = ("intake", "requirements", "plan")


def describe(stage: StageRecord, options: WorkflowOptions) -> str:
    if stage.name == "humanisation" and not options.humanisation:
        return f"{stage.title}: off"
    if not stage.implemented:
        return f"{stage.title}: placeholder (Phase {stage.phase})"
    return stage.title


class PlanStage(Stage):
    name, title = "plan", "Plan"

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        steps = [describe(s, ctx.options) for s in ctx.stages if s.name not in _ALWAYS_DONE]
        plan = {
            "steps": steps,
            "max_revision_rounds": ctx.options.max_revision_rounds,
            "humanisation": ctx.options.humanisation,
        }
        if not answers:
            return StageOutcome.ask([DecisionRequest(
                key=KEY, stage=self.name, kind="approve",
                prompt="Run the workflow with this plan?",
                reason=" → ".join(steps) + f". Up to {ctx.options.max_revision_rounds} revision round(s).",
                options=[DecisionOption(id=APPROVE, label="Approve plan"),
                         DecisionOption(id=STOP_OPTION, label="Stop")],
                recommended=APPROVE, allow_skip=False, autopilot=True,
            )], summary="Waiting for you to approve the plan.")
        if answers.get(KEY) == APPROVE:
            return StageOutcome(summary="Plan approved: " + " → ".join(steps) + ".", update={"plan": plan})
        return StageOutcome(summary="You stopped the workflow at the plan.", goto=STOP,
                            update={"outcome": "Stopped at the plan — nothing was changed."})
