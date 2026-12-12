"""
reviews.py — Reading a paper's LLM Council reports
=====================================================
Reports are produced by the workflow (baseline and final validation); this
service only lists and returns them, for the paper they belong to.
"""

from __future__ import annotations

from app.review import ReviewReport, ReviewRepository
from app.services.errors import ReviewNotFoundError
from app.services.sessions import SessionService


class ReviewService:
    def __init__(self, sessions: SessionService, repository: ReviewRepository) -> None:
        self._sessions = sessions
        self._repository = repository

    async def reviews(self, session_id: str) -> list[ReviewReport]:
        """The paper's council reports, newest first."""
        await self._sessions.get(session_id)
        return list(reversed(await self._repository.list_reviews(session_id)))

    async def review(self, session_id: str, review_id: str) -> ReviewReport:
        await self._sessions.get(session_id)
        report = await self._repository.get_review(session_id, review_id)
        if report is None:
            raise ReviewNotFoundError(review_id)
        return report
