"""ports.py — Where guidelines and approved requirement sets are kept."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.requirements.models import GuidelineDocument, RequirementSet


class RequirementsRepository(ABC):
    @abstractmethod
    async def add_guideline(self, guideline: GuidelineDocument) -> GuidelineDocument: ...

    @abstractmethod
    async def list_guidelines(self, session_id: str) -> list[GuidelineDocument]:
        """The paper's guideline documents, oldest first."""

    @abstractmethod
    async def delete_guideline(self, session_id: str, guideline_id: str) -> bool:
        """False if the paper has no such guideline."""

    @abstractmethod
    async def add_requirement_set(self, requirement_set: RequirementSet) -> RequirementSet:
        """Store a new set; its number must be the next one for the paper."""

    @abstractmethod
    async def list_requirement_sets(self, session_id: str) -> list[RequirementSet]:
        """Every approved set of the paper, oldest (v1) first."""

    async def latest_requirement_set(self, session_id: str) -> Optional[RequirementSet]:
        sets = await self.list_requirement_sets(session_id)
        return sets[-1] if sets else None
