"""Revision Agent (Phase 5): targeted edits for the council's issues and the plagiarism decisions."""

from app.revision.apply import RevisionApplyError, apply_edits
from app.revision.citations import CitationLookup, FoundSource, NoCitationLookup, SemanticScholarLookup
from app.revision.models import (
    CITE_TOKEN, NotAddressed, PlannedEdit, ProposedEdit, RevisionPlanAnswer, RevisionProposal, UnaddressedIssue,
)
from app.revision.planner import LLMRevisionPlanner, RevisionPlanner
from app.revision.reviser import Reviser, RevisionAgent, RevisionInput, UnavailableRevisionAgent

__all__ = [
    "CITE_TOKEN", "CitationLookup", "FoundSource", "LLMRevisionPlanner", "NoCitationLookup", "NotAddressed",
    "PlannedEdit", "ProposedEdit", "Reviser", "RevisionAgent", "RevisionApplyError", "RevisionInput",
    "RevisionPlanAnswer", "RevisionPlanner", "RevisionProposal", "SemanticScholarLookup", "UnaddressedIssue",
    "UnavailableRevisionAgent", "apply_edits",
]
