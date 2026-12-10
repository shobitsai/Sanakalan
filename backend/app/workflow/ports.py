"""ports.py — Where workflow runs are stored (implemented by app.db's memory and SQL repositories)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Optional

from app.workflow.models import WorkflowRun, WorkflowStatus


class WorkflowRepository(ABC):
    @abstractmethod
    async def add_run(self, run: WorkflowRun) -> WorkflowRun: ...

    @abstractmethod
    async def get_run(self, run_id: str) -> Optional[WorkflowRun]: ...

    @abstractmethod
    async def latest_run(self, session_id: str) -> Optional[WorkflowRun]:
        """The session's most recently started run."""

    @abstractmethod
    async def list_runs_with_status(self, status: WorkflowStatus) -> list[WorkflowRun]:
        """Every run in `status` (e.g. runs a restart interrupted)."""

    @abstractmethod
    async def update_run(self, run_id: str, **changes: Any) -> WorkflowRun:
        """Apply field changes, bump `updated_at`, return the updated run."""
