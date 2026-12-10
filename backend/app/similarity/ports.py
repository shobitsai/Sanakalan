"""ports.py — The similarity engine the workflow depends on."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.documents import Manuscript
from app.similarity.models import SimilarityReport


class SimilarityEngine(ABC):
    name: str

    @abstractmethod
    async def check(
        self, manuscript: Manuscript, version_id: str, only_parts: Optional[list[str]] = None
    ) -> SimilarityReport:
        """Check the paper (or only the parts that changed) against external sources."""
