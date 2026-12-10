"""memory.py — In-process repository (development and tests; lost on restart)."""

from __future__ import annotations

from typing import Any, Optional

from app.db.models import ChatMessage, DocumentVersion, Session, SessionStatus, _now
from app.db.repositories import AppRepository
from app.decisions.models import Decision, DecisionStatus
from app.validation.ledger import ValidationResult
from app.workflow.models import WorkflowRun, WorkflowStatus


class InMemoryRepository(AppRepository):
    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}
        self._messages: dict[str, list[ChatMessage]] = {}
        self._versions: dict[str, DocumentVersion] = {}
        self._runs: dict[str, WorkflowRun] = {}
        self._decisions: dict[str, Decision] = {}
        self._results: list[ValidationResult] = []

    async def initialize(self) -> None:
        pass

    async def close(self) -> None:
        pass

    # ── sessions ──────────────────────────────────────────────

    async def add_session(self, session: Session) -> Session:
        self._sessions[session.id] = session.model_copy()
        return session

    async def get_session(self, session_id: str) -> Optional[Session]:
        session = self._sessions.get(session_id)
        return session.model_copy() if session else None

    async def list_sessions(self, limit: int) -> list[Session]:
        ordered = sorted(self._sessions.values(), key=lambda s: s.updated_at, reverse=True)
        return [s.model_copy() for s in ordered[:limit]]

    async def list_sessions_with_status(self, status: SessionStatus) -> list[Session]:
        return [s.model_copy() for s in self._sessions.values() if s.status == status]

    async def update_session(self, session_id: str, **changes: Any) -> Session:
        if session_id not in self._sessions:
            raise KeyError(session_id)
        updated = self._sessions[session_id].model_copy(update={**changes, "updated_at": _now()})
        self._sessions[session_id] = updated
        return updated.model_copy()

    async def delete_session(self, session_id: str) -> None:
        # everything that belongs to the session goes with it (ON DELETE CASCADE in SQL)
        self._sessions.pop(session_id, None)
        self._messages.pop(session_id, None)
        self._versions = {k: v for k, v in self._versions.items() if v.session_id != session_id}
        self._runs = {k: r for k, r in self._runs.items() if r.session_id != session_id}
        self._decisions = {k: d for k, d in self._decisions.items() if d.session_id != session_id}
        self._results = [r for r in self._results if r.session_id != session_id]

    # ── chat ──────────────────────────────────────────────────

    async def add_message(self, message: ChatMessage) -> ChatMessage:
        self._messages.setdefault(message.session_id, []).append(message)
        return message

    async def list_messages(self, session_id: str) -> list[ChatMessage]:
        return list(self._messages.get(session_id, []))

    # ── versions ──────────────────────────────────────────────

    async def add_version(self, version: DocumentVersion) -> DocumentVersion:
        self._versions[version.id] = version
        return version

    async def get_version(self, version_id: str) -> Optional[DocumentVersion]:
        return self._versions.get(version_id)

    async def list_versions(self, session_id: str) -> list[DocumentVersion]:
        return sorted((v for v in self._versions.values() if v.session_id == session_id), key=lambda v: v.number)

    # ── workflow runs ─────────────────────────────────────────

    async def add_run(self, run: WorkflowRun) -> WorkflowRun:
        self._runs[run.id] = run.model_copy(deep=True)
        return run

    async def get_run(self, run_id: str) -> Optional[WorkflowRun]:
        run = self._runs.get(run_id)
        return run.model_copy(deep=True) if run else None

    async def latest_run(self, session_id: str) -> Optional[WorkflowRun]:
        runs = sorted((r for r in self._runs.values() if r.session_id == session_id), key=lambda r: r.created_at)
        return runs[-1].model_copy(deep=True) if runs else None

    async def list_runs_with_status(self, status: WorkflowStatus) -> list[WorkflowRun]:
        return [r.model_copy(deep=True) for r in self._runs.values() if r.status == status]

    async def update_run(self, run_id: str, **changes: Any) -> WorkflowRun:
        if run_id not in self._runs:
            raise KeyError(run_id)
        # validate like the SQL repository does (nested models arrive as models or dicts)
        data = {**self._runs[run_id].model_dump(), **changes, "updated_at": _now()}
        self._runs[run_id] = WorkflowRun.model_validate(data)
        return self._runs[run_id].model_copy(deep=True)

    # ── decisions ─────────────────────────────────────────────

    async def add_decision(self, decision: Decision) -> Decision:
        self._decisions[decision.id] = decision.model_copy()
        return decision

    async def save_decision(self, decision: Decision) -> Decision:
        if decision.id not in self._decisions:
            raise KeyError(decision.id)
        self._decisions[decision.id] = decision.model_copy()
        return decision

    async def list_decisions(
        self, session_id: str, run_id: Optional[str] = None, status: Optional[DecisionStatus] = None
    ) -> list[Decision]:
        found = [
            d for d in self._decisions.values()
            if d.session_id == session_id and run_id in (None, d.run_id) and status in (None, d.status)
        ]
        return [d.model_copy() for d in sorted(found, key=lambda d: d.created_at)]

    # ── validation ledger ─────────────────────────────────────

    async def add_result(self, result: ValidationResult) -> ValidationResult:
        self._results.append(result.model_copy())
        return result

    async def list_results(self, version_id: str) -> list[ValidationResult]:
        return [r.model_copy() for r in self._results if r.version_id == version_id]
