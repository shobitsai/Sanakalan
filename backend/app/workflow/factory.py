"""
factory.py — The stage registry and the workflow graph
=========================================================
The pipeline is this ordered list. To build a stage for real (e.g. the
Revision Agent in Phase 5): implement it as a Stage and put it in its place
here — the graph, the run timeline and the UI follow the registry.
"""

from __future__ import annotations

from typing import Any

from app.agent import FormattingAgent
from app.config import Settings
from app.formatting import LatexCompiler
from app.journals import JournalCatalog
from app.requirements.parser import GuidelineParser
from app.requirements.ports import RequirementsRepository
from app.review import ReviewCouncil, ReviewRepository
from app.humanisation import Humaniser
from app.revision import RevisionAgent
from app.similarity import SimilarityEngine
from app.validation import FormattingValidator, ValidationLedger
from app.versions import VersionStore
from app.workflow.graph import WorkflowGraph
from app.workflow.models import WorkflowOptions
from app.workflow.stages.review import CouncilCheck
from app.workflow.stages import (
    ApprovalStage,
    BaselineStage,
    FinalValidationStage,
    FormattingStage,
    HumanisationStage,
    IntakeStage,
    PlanStage,
    RequirementsStage,
    RevisionStage,
    Stage,
)


def build_stages(
    agent: FormattingAgent,
    versions: VersionStore,
    journals: JournalCatalog,
    compiler: LatexCompiler,
    validator: FormattingValidator,
    similarity: SimilarityEngine,
    ledger: ValidationLedger,
    guideline_parser: GuidelineParser,
    requirements: RequirementsRepository,
    council: ReviewCouncil,
    reviews: ReviewRepository,
    reviser: RevisionAgent,
    humaniser: Humaniser,
    revert_drop: float = 0.25,
) -> list[Stage]:
    revision = RevisionStage(reviser, versions, reviews, ledger)
    council_check = CouncilCheck(council, reviews, ledger, journals, versions)
    return [
        IntakeStage(versions),
        RequirementsStage(journals, versions, validator, guideline_parser, requirements),
        PlanStage(),
        BaselineStage(versions, similarity, ledger, council_check),
        revision,
        HumanisationStage(humaniser, versions),
        FormattingStage(agent, versions, ledger),
        FinalValidationStage(versions, journals, compiler, validator, similarity, ledger, council_check,
                             revision_available=revision.implemented, revert_drop=revert_drop),
        ApprovalStage(versions, ledger),
    ]


def build_workflow_graph(checkpointer: Any, **dependencies: Any) -> WorkflowGraph:
    """The workflow graph over the registered stages (`dependencies`: see build_stages)."""
    return WorkflowGraph(build_stages(**dependencies), checkpointer)


def default_options(settings: Settings) -> WorkflowOptions:
    return WorkflowOptions(autopilot=settings.workflow.autopilot_default,
                           max_revision_rounds=settings.workflow.max_revision_rounds)
