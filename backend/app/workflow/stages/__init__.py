"""The workflow's stages, in pipeline order (see app/workflow/factory.py for the registry)."""

from app.workflow.stages.approval import ApprovalStage
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.stages.baseline import BaselineStage
from app.workflow.stages.final_validation import FinalValidationStage
from app.workflow.stages.formatting import FormattingStage
from app.workflow.stages.intake import IntakeStage
from app.workflow.stages.placeholders import HumanisationStage, RevisionStage
from app.workflow.stages.plan import PlanStage
from app.workflow.stages.requirements import RequirementsStage

__all__ = [
    "ApprovalStage", "BaselineStage", "FinalValidationStage", "FormattingStage", "HumanisationStage", "IntakeStage",
    "PlanStage", "RequirementsStage", "RevisionStage", "Stage", "StageContext", "StageOutcome",
]
