"""ports.py — The similarity engine the workflow depends on."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.documents import Manuscript
from app.similarity.models import FlaggedSource, SimilarityFinding, SimilarityReport


class SimilarityEngine(ABC):
    name: str

    @abstractmethod
    async def check(
        self, manuscript: Manuscript, version_id: str, only_parts: Optional[list[str]] = None
    ) -> SimilarityReport:
        """Check the paper (or only the parts that changed) against external sources."""

    async def compare(
        self, manuscript: Manuscript, version_id: str, only_parts: Optional[list[str]], sources: list[FlaggedSource]
    ) -> list[SimilarityFinding]:
        """Compare the paper (or only the parts that changed) directly with sources flagged before — a reworded
        copy may no longer be found by searching, but still matches its source. Engines that can't: none."""
        return []
