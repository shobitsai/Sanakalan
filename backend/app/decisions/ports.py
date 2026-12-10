"""ports.py — Where decisions are stored (implemented by app.db's memory and SQL repositories)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.decisions.models import Decision, DecisionStatus


class DecisionRepository(ABC):
    @abstractmethod
    async def add_decision(self, decision: Decision) -> Decision: ...

    @abstractmethod
    async def save_decision(self, decision: Decision) -> Decision:
        """Store the decision's answer / status (the record must exist)."""

    @abstractmethod
    async def list_decisions(
        self, session_id: str, run_id: Optional[str] = None, status: Optional[DecisionStatus] = None
    ) -> list[Decision]:
        """Oldest first, optionally limited to one run and/or status."""
