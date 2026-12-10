"""
ledger.py — Which checks passed for which exact version
==========================================================
Every check family (formatting, similarity, review, approval) records its
result against ONE document version. Final validation only trusts a PASS
recorded for the very version it is about to approve: an edit creates a new
version, which starts with an empty ledger (architecture §13).
"""

from __future__ import annotations

import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Iterable, Optional

from pydantic import BaseModel, Field


class CheckFamily(str, Enum):
    FORMATTING = "formatting"  # journal rules (FormattingValidator)
    SIMILARITY = "similarity"  # plagiarism / novelty (similarity engine)
    REVIEW = "review"          # LLM Council score (Phase 4)
    APPROVAL = "approval"      # the user's final approval


class LedgerStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    SKIPPED = "skipped"  # not run: engine not configured / stage not built yet


class ValidationResult(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    version_id: str
    check_family: CheckFamily
    status: LedgerStatus
    summary: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    evidence_ref: Optional[str] = Field(default=None, description="Stored artifact backing the result (e.g. report.json key)")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ValidationLedger(ABC):
    @abstractmethod
    async def add_result(self, result: ValidationResult) -> ValidationResult: ...

    @abstractmethod
    async def list_results(self, version_id: str) -> list[ValidationResult]:
        """Every result recorded for this exact version, oldest first."""


def latest_result(results: Iterable[ValidationResult], family: CheckFamily) -> Optional[ValidationResult]:
    """The most recent result of one family (results are oldest first)."""
    found = [r for r in results if r.check_family == family]
    return found[-1] if found else None
