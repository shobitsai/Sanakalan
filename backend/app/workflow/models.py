"""
models.py — Workflow runs as the user and the UI see them
============================================================
A `WorkflowRun` is the persisted summary of one pass through the stages
(status, per-stage progress, the final version). The graph's own state —
everything needed to resume — lives in the LangGraph checkpoint.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WorkflowStatus(str, Enum):
    RUNNING = "running"
    AWAITING_INPUT = "awaiting_input"  # paused on decisions
    COMPLETED = "completed"            # approved: a FINAL version exists
    STOPPED = "stopped"                # the user stopped it (plan rejected, not approved, stop)
    FAILED = "failed"

    @property
    def active(self) -> bool:
        return self in (WorkflowStatus.RUNNING, WorkflowStatus.AWAITING_INPUT)


class StageStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    WAITING = "waiting"      # asked the user, waiting for decisions
    COMPLETED = "completed"
    SKIPPED = "skipped"      # nothing to do / turned off / not built yet
    FAILED = "failed"


class StageRecord(BaseModel):
    name: str
    title: str
    implemented: bool = Field(description="False: a placeholder that passes the paper through")
    phase: Optional[int] = Field(default=None, description="Implementation-plan phase that builds it fully")
    status: StageStatus = StageStatus.PENDING
    summary: str = ""
    version_id: Optional[str] = Field(default=None, description="Version this stage produced")
    runs: int = 0  # times it ran (stages after revision repeat in a loop)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class WorkflowOptions(BaseModel):
    autopilot: bool = Field(default=False, description="Auto-accept recommended plan / edit decisions")
    humanisation: bool = Field(default=False, description="Run the opt-in readability pass")
    max_revision_rounds: int = Field(default=2, ge=0, le=5)
    instructions: str = Field(default="", max_length=4000,
                              description="The author's own requirements, e.g. 'at most 12 pages'")


class WorkflowRun(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    status: WorkflowStatus = WorkflowStatus.RUNNING
    current_stage: Optional[str] = None
    options: WorkflowOptions = Field(default_factory=WorkflowOptions)
    stages: list[StageRecord] = Field(default_factory=list)
    base_version_id: Optional[str] = None
    final_version_id: Optional[str] = None
    outcome: str = ""  # one-line result shown to the user
    error: Optional[str] = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)

    def stage(self, name: str) -> StageRecord:
        return next(s for s in self.stages if s.name == name)


class WorkflowEvent(BaseModel):
    """Streamed while a run executes (forwarded to clients as workspace events)."""

    # stage: a stage started / finished · autopilot: decisions taken for the user
    # decisions: the run paused for the user · done: the run ended
    type: Literal["status", "warning", "stage", "autopilot", "decisions", "done"]
    message: str
    data: dict[str, Any] = Field(default_factory=dict)
