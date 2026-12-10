"""intake.py — [1] The paper the run starts from (already uploaded and structured as an immutable version)."""

from __future__ import annotations

from app.decisions import DecisionAnswers
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState


class IntakeStage(Stage):
    name, title = "intake", "Intake"

    def __init__(self, versions: VersionStore) -> None:
        self._versions = versions

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        version = await self._versions.get(state["base_version_id"])
        manuscript = await self._versions.read_manuscript(version)
        words = sum(len(s.content.split()) for s in manuscript.sections) + len(manuscript.abstract.split())
        ctx.status(f"Starting from V{version.number}: “{manuscript.title or 'untitled'}”.")
        return StageOutcome(
            summary=(f"V{version.number} ({version.kind.value}): {len(manuscript.sections)} sections, "
                     f"{len(manuscript.references)} references, about {words} words."),
            update={"current_version_id": version.id},
        )
