"""
base.py — What a workflow stage is
=====================================
A stage is one step of the pipeline. It reads the workflow state, does its
work through injected tools/agents, and returns a `StageOutcome`:

* done        → summary (+ state update, + the version it produced)
* needs input → `decisions` to ask; the graph pauses, and once the user
                answers it runs the stage again with `answers`
* routing     → `goto` another stage (bounded loops) or STOP

Stages never persist run progress themselves: the graph streams what
happens and the workflow service records it. Stages that are not built yet
are placeholders (`implemented = False`) that pass the paper through.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

from app.decisions import DecisionAnswers, DecisionRequest
from app.workflow.models import StageRecord, StageStatus, WorkflowOptions
from app.workflow.state import WorkflowState

Emit = Callable[[str, Literal["status", "warning"]], None]


@dataclass
class StageContext:
    run_id: str
    session_id: str
    options: WorkflowOptions
    stages: list[StageRecord]  # the whole pipeline, as registered (e.g. for the plan)
    emit: Emit  # progress lines shown live to the user

    def status(self, message: str) -> None:
        self.emit(message, "status")

    def warning(self, message: str) -> None:
        self.emit(message, "warning")


@dataclass
class StageOutcome:
    summary: str
    status: StageStatus = StageStatus.COMPLETED
    update: dict[str, Any] = field(default_factory=dict)
    decisions: list[DecisionRequest] = field(default_factory=list)
    goto: Optional[str] = None
    version_id: Optional[str] = None

    @classmethod
    def ask(cls, decisions: list[DecisionRequest], summary: str, update: Optional[dict[str, Any]] = None) -> "StageOutcome":
        return cls(summary=summary, status=StageStatus.WAITING, decisions=decisions, update=update or {})


class Stage(ABC):
    name: str
    title: str
    implemented: bool = True
    phase: Optional[int] = None  # implementation-plan phase that builds it fully

    def record(self) -> StageRecord:
        return StageRecord(name=self.name, title=self.title, implemented=self.implemented, phase=self.phase)

    @abstractmethod
    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        """Do the stage's work; `answers` holds the user's answers when it asked before (else empty)."""
