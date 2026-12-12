"""
reviews.py — A paper's LLM Council reports (REST)
====================================================
GET /sessions/{id}/reviews           the paper's council reports (summaries), newest first
GET /sessions/{id}/reviews/{rid}     one full report: criteria, issues by section, disagreements

Reports are made by the workflow (baseline analysis and final validation).
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel

from app.api.dependencies import WorkspaceDep
from app.review.models import ReviewReport

router = APIRouter(prefix="/sessions/{session_id}", tags=["Reviews"])


class ReviewSummary(BaseModel):
    id: str
    version_id: str
    run_id: Optional[str]
    available: bool
    overall: Optional[float]
    passed: Optional[bool]
    headline: str
    failed_criteria: list[str]
    major_issues: int
    issues: int
    reviewers: int
    created_at: datetime

    @classmethod
    def of(cls, report: ReviewReport) -> "ReviewSummary":
        return cls(
            id=report.id, version_id=report.version_id, run_id=report.run_id, available=report.available,
            overall=report.overall, passed=report.passed, headline=report.headline(),
            failed_criteria=[c.id for c in report.failed_criteria], major_issues=len(report.major_issues),
            issues=len(report.issues), reviewers=sum(r.status != "failed" for r in report.reviewers),
            created_at=report.created_at,
        )


@router.get("/reviews", response_model=list[ReviewSummary], summary="The paper's council reports")
async def list_reviews(session_id: str, workspace: WorkspaceDep) -> list[ReviewSummary]:
    return [ReviewSummary.of(r) for r in await workspace.reviews.reviews(session_id)]


@router.get("/reviews/{review_id}", response_model=ReviewReport, summary="One council report")
async def get_review(session_id: str, review_id: str, workspace: WorkspaceDep) -> ReviewReport:
    return await workspace.reviews.review(session_id, review_id)
