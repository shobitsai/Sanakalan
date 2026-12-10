"""
models.py — Human-in-the-loop decisions
==========================================
One generic shape for everything the workflow asks a person: resolving a
conflict, approving a plan, choosing rewrite / cite / retain for a flagged
passage, answering a formatting question, approving the final version.

A stage asks with a `DecisionRequest`; the workflow stores it as a
`Decision`, which is also the audit trail (who answered, what, when).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Literal, Optional

from pydantic import BaseModel, Field

# choice: pick one option · text: free-text answer · approve: a gate (approve / don't)
# review_diff: accept or reject a proposed edit (Phase 5 / 6)
DecisionKind = Literal["choice", "text", "approve", "review_diff"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class DecisionOption(BaseModel):
    id: str
    label: str
    description: str = ""


class DecisionRequest(BaseModel):
    """What a workflow stage asks the user."""

    key: str = Field(description="Stable id within the asking stage, e.g. 'plan.approve' or a question id")
    stage: str
    kind: DecisionKind
    prompt: str
    reason: str = Field(default="", description="Why this is asked (rule, finding, conflict)")
    options: list[DecisionOption] = Field(default_factory=list)
    recommended: Optional[str] = Field(default=None, description="Option id the system recommends")
    placeholder: str = ""
    allow_skip: bool = True
    autopilot: bool = Field(
        default=False, description="Autopilot may take the recommended option (never for conflicts, integrity or approval)"
    )
    context: dict[str, str] = Field(default_factory=dict, description="What the answer refers to; not shown")


class DecisionStatus(str, Enum):
    PENDING = "pending"
    ANSWERED = "answered"
    SKIPPED = "skipped"      # answered with nothing (the stage keeps things as they are)
    CANCELLED = "cancelled"  # the run stopped before anyone answered


class Decision(DecisionRequest):
    """A stored decision: the request, its answer and who gave it."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    run_id: str
    status: DecisionStatus = DecisionStatus.PENDING
    answer: Optional[str] = None
    answered_by: Optional[Literal["user", "autopilot"]] = None
    created_at: datetime = Field(default_factory=_now)
    answered_at: Optional[datetime] = None

    def resolved(self, answer: Optional[str], by: Literal["user", "autopilot"]) -> "Decision":
        """This decision answered (an empty answer means skipped)."""
        value = answer.strip() if isinstance(answer, str) and answer.strip() else None
        return self.model_copy(update={
            "status": DecisionStatus.ANSWERED if value else DecisionStatus.SKIPPED,
            "answer": value, "answered_by": by, "answered_at": _now(),
        })


# Answers given to a batch of decisions: decision key → option id / text (None = skipped)
DecisionAnswers = dict[str, Optional[str]]
