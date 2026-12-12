"""
repositories.py — The full set of persistence ports one database serves
==========================================================================
Each context owns its port (workspace, workflow runs, decisions, the
validation ledger, requirements, council reviews); a database adapter implements all of them over one
connection pool. The composition root hands the same object to every
context, each of which only sees its own port.
"""

from __future__ import annotations

from abc import ABC

from app.db.base import WorkspaceRepository
from app.decisions.ports import DecisionRepository
from app.requirements.ports import RequirementsRepository
from app.review.ports import ReviewRepository
from app.validation.ledger import ValidationLedger
from app.workflow.ports import WorkflowRepository


class AppRepository(WorkspaceRepository, WorkflowRepository, DecisionRepository, ValidationLedger,
                    RequirementsRepository, ReviewRepository, ABC):
    """Every repository port of the application."""
