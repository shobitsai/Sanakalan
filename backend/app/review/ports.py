"""
ports.py — Where council reports are kept
============================================
Reports are stored whole (JSON) per paper version; a report is found again by
the content it reviewed, so an unchanged text is not reviewed twice.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Optional

from app.review.models import ReviewReport


class ReviewRepository(ABC):
    @abstractmethod
    async def add_review(self, report: ReviewReport) -> ReviewReport: ...

    @abstractmethod
    async def get_review(self, session_id: str, review_id: str) -> Optional[ReviewReport]: ...

    @abstractmethod
    async def list_reviews(self, session_id: str) -> list[ReviewReport]:
        """The paper's reports, oldest first."""

    @abstractmethod
    async def find_review(self, session_id: str, content_hash: str, rubric_version: str) -> Optional[ReviewReport]:
        """The newest completed report of this paper on exactly this content and rubric, if any."""
