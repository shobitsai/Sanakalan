"""adapters.py — SimilarityEngine implementations."""

from __future__ import annotations

from typing import Optional

from app.documents import Manuscript
from app.similarity.models import SimilarityReport
from app.similarity.ports import SimilarityEngine

NOT_CONFIGURED = "No similarity engine is configured yet — the plagiarism check was not run."


class UnavailableSimilarityEngine(SimilarityEngine):
    """Used until the similarity-service is connected: every check reports that it did not run."""

    name = "none"

    async def check(
        self, manuscript: Manuscript, version_id: str, only_parts: Optional[list[str]] = None
    ) -> SimilarityReport:
        return SimilarityReport(engine=self.name, available=False, limitations=[NOT_CONFIGURED])
