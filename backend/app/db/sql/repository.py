"""
repository.py — Every repository port on PostgreSQL via SQLAlchemy
=====================================================================
Workspace (sessions, chat, versions), workflow runs, decisions, the
validation ledger, guidelines and requirement sets. Metadata only — document files live in object storage (MinIO/local).
The schema is owned by Alembic migrations: `initialize()` connects and
checks the database is at the expected revision, it never creates tables.

Rows (`tables.py`) are converted to and from the Pydantic models that the
rest of the application uses, so nothing outside `app.db` depends on SQLAlchemy.
"""

from __future__ import annotations

from typing import Any, Optional

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.db.models import ChatMessage, DocumentVersion, Session, SessionStatus, _now
from app.db.repositories import AppRepository
from app.db.sql.engine import create_engine
from app.db.sql.schema import ensure_schema_current
from app.db.sql.tables import (
    ChatMessageRow,
    DecisionRow,
    DocumentVersionRow,
    GuidelineRow,
    RequirementSetRow,
    ReviewReportRow,
    SessionRow,
    ValidationResultRow,
    WorkflowRunRow,
)
from app.decisions.models import Decision, DecisionStatus
from app.requirements.models import GuidelineDocument, RequirementSet
from app.review.models import ReviewReport
from app.validation.ledger import ValidationResult
from app.workflow.models import WorkflowRun, WorkflowStatus

_SESSION_FIELDS = frozenset(
    {"title", "journal_id", "article_type", "status", "active_run_id", "current_version_id"}
)
_RUN_FIELDS = frozenset(
    {"status", "current_stage", "options", "stages", "base_version_id", "final_version_id", "outcome", "error"}
)
# Decision fields kept in the row's `request` JSON (what was asked, as asked)
_REQUEST_FIELDS = {"prompt", "reason", "options", "recommended", "placeholder", "allow_skip", "autopilot", "context"}


class SqlRepository(AppRepository):
    def __init__(
        self,
        database_url: str,
        pool_min_size: int = 1,
        pool_max_size: int = 10,
        verify_schema: bool = True,
    ) -> None:
        self._database_url = database_url
        self._pool_min_size = pool_min_size
        self._pool_max_size = pool_max_size
        self._verify_schema = verify_schema
        self._engine: Optional[AsyncEngine] = None
        self._sessions: Optional[async_sessionmaker[AsyncSession]] = None

    async def initialize(self) -> None:
        self._engine = create_engine(self._database_url, self._pool_min_size, self._pool_max_size)
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)
        if self._verify_schema:
            async with self._engine.connect() as conn:
                await ensure_schema_current(conn)

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()

    # ── sessions ──────────────────────────────────────────────

    async def add_session(self, session: Session) -> Session:
        async with self._sessions.begin() as db:
            db.add(_session_row(session))
        return session

    async def get_session(self, session_id: str) -> Optional[Session]:
        async with self._sessions() as db:
            row = await db.get(SessionRow, session_id)
            return _session(row) if row else None

    async def list_sessions(self, limit: int) -> list[Session]:
        async with self._sessions() as db:
            rows = await db.scalars(select(SessionRow).order_by(SessionRow.updated_at.desc()).limit(limit))
            return [_session(row) for row in rows]

    async def list_sessions_with_status(self, status: SessionStatus) -> list[Session]:
        async with self._sessions() as db:
            rows = await db.scalars(select(SessionRow).where(SessionRow.status == status.value))
            return [_session(row) for row in rows]

    async def update_session(self, session_id: str, **changes: Any) -> Session:
        unknown = set(changes) - _SESSION_FIELDS
        if unknown:
            raise ValueError(f"Cannot update session fields: {', '.join(sorted(unknown))}")
        async with self._sessions.begin() as db:
            row = await db.get(SessionRow, session_id, with_for_update=True)
            if row is None:
                raise KeyError(session_id)
            for field, value in changes.items():
                setattr(row, field, value.value if hasattr(value, "value") else value)
            row.updated_at = _now()
        return _session(row)

    async def delete_session(self, session_id: str) -> None:
        # messages and versions go with it (ON DELETE CASCADE)
        async with self._sessions.begin() as db:
            await db.execute(delete(SessionRow).where(SessionRow.id == session_id))

    # ── chat ──────────────────────────────────────────────────

    async def add_message(self, message: ChatMessage) -> ChatMessage:
        async with self._sessions.begin() as db:
            db.add(ChatMessageRow(
                id=message.id, session_id=message.session_id, role=message.role.value,
                content=message.content, data=message.data, created_at=message.created_at,
            ))
        return message

    async def list_messages(self, session_id: str) -> list[ChatMessage]:
        async with self._sessions() as db:
            rows = await db.scalars(
                select(ChatMessageRow).where(ChatMessageRow.session_id == session_id)
                .order_by(ChatMessageRow.created_at)
            )
            return [
                ChatMessage(id=r.id, session_id=r.session_id, role=r.role, content=r.content,
                            data=r.data, created_at=r.created_at)
                for r in rows
            ]

    # ── versions ──────────────────────────────────────────────

    async def add_version(self, version: DocumentVersion) -> DocumentVersion:
        async with self._sessions.begin() as db:
            db.add(DocumentVersionRow(
                id=version.id, session_id=version.session_id, number=version.number,
                kind=version.kind.value, parent_id=version.parent_id, journal_id=version.journal_id,
                article_type=version.article_type, summary=version.summary,
                artifacts={name: ref.model_dump() for name, ref in version.artifacts.items()},
                compiled=version.compiled, validation_passed=version.validation_passed,
                error_count=version.error_count, warning_count=version.warning_count,
                created_by_stage=version.created_by_stage, changed_sections=version.changed_sections,
                created_at=version.created_at,
            ))
        return version

    async def get_version(self, version_id: str) -> Optional[DocumentVersion]:
        async with self._sessions() as db:
            row = await db.get(DocumentVersionRow, version_id)
            return _version(row) if row else None

    async def list_versions(self, session_id: str) -> list[DocumentVersion]:
        async with self._sessions() as db:
            rows = await db.scalars(
                select(DocumentVersionRow).where(DocumentVersionRow.session_id == session_id)
                .order_by(DocumentVersionRow.number)
            )
            return [_version(row) for row in rows]

    # ── workflow runs ─────────────────────────────────────────

    async def add_run(self, run: WorkflowRun) -> WorkflowRun:
        async with self._sessions.begin() as db:
            db.add(WorkflowRunRow(
                id=run.id, session_id=run.session_id, status=run.status.value, current_stage=run.current_stage,
                options=run.options.model_dump(mode="json"),
                stages=[stage.model_dump(mode="json") for stage in run.stages],
                base_version_id=run.base_version_id, final_version_id=run.final_version_id,
                outcome=run.outcome, error=run.error, created_at=run.created_at, updated_at=run.updated_at,
            ))
        return run

    async def get_run(self, run_id: str) -> Optional[WorkflowRun]:
        async with self._sessions() as db:
            row = await db.get(WorkflowRunRow, run_id)
            return _run(row) if row else None

    async def latest_run(self, session_id: str) -> Optional[WorkflowRun]:
        async with self._sessions() as db:
            row = await db.scalar(
                select(WorkflowRunRow).where(WorkflowRunRow.session_id == session_id)
                .order_by(WorkflowRunRow.created_at.desc()).limit(1)
            )
            return _run(row) if row else None

    async def list_runs_with_status(self, status: WorkflowStatus) -> list[WorkflowRun]:
        async with self._sessions() as db:
            rows = await db.scalars(select(WorkflowRunRow).where(WorkflowRunRow.status == status.value))
            return [_run(row) for row in rows]

    async def update_run(self, run_id: str, **changes: Any) -> WorkflowRun:
        unknown = set(changes) - _RUN_FIELDS
        if unknown:
            raise ValueError(f"Cannot update workflow run fields: {', '.join(sorted(unknown))}")
        # validate through the model, then store its JSON form (enums → values, nested models → dicts)
        async with self._sessions.begin() as db:
            row = await db.get(WorkflowRunRow, run_id, with_for_update=True)
            if row is None:
                raise KeyError(run_id)
            data = WorkflowRun.model_validate({**_run(row).model_dump(), **changes}).model_dump(mode="json")
            for field in changes:
                setattr(row, field, data[field])
            row.updated_at = _now()
        return _run(row)

    # ── decisions ─────────────────────────────────────────────

    async def add_decision(self, decision: Decision) -> Decision:
        async with self._sessions.begin() as db:
            db.add(_decision_row(decision))
        return decision

    async def save_decision(self, decision: Decision) -> Decision:
        async with self._sessions.begin() as db:
            row = await db.get(DecisionRow, decision.id, with_for_update=True)
            if row is None:
                raise KeyError(decision.id)
            row.status, row.answer = decision.status.value, decision.answer
            row.answered_by, row.answered_at = decision.answered_by, decision.answered_at
        return decision

    async def list_decisions(
        self, session_id: str, run_id: Optional[str] = None, status: Optional[DecisionStatus] = None
    ) -> list[Decision]:
        query = select(DecisionRow).where(DecisionRow.session_id == session_id)
        if run_id is not None:
            query = query.where(DecisionRow.run_id == run_id)
        if status is not None:
            query = query.where(DecisionRow.status == status.value)
        async with self._sessions() as db:
            rows = await db.scalars(query.order_by(DecisionRow.created_at))
            return [_decision(row) for row in rows]

    # ── validation ledger ─────────────────────────────────────

    async def add_result(self, result: ValidationResult) -> ValidationResult:
        async with self._sessions.begin() as db:
            db.add(ValidationResultRow(
                id=result.id, session_id=result.session_id, version_id=result.version_id,
                check_family=result.check_family.value, status=result.status.value, summary=result.summary,
                details=result.details, evidence_ref=result.evidence_ref, created_at=result.created_at,
            ))
        return result

    async def list_results(self, version_id: str) -> list[ValidationResult]:
        async with self._sessions() as db:
            rows = await db.scalars(
                select(ValidationResultRow).where(ValidationResultRow.version_id == version_id)
                .order_by(ValidationResultRow.created_at)
            )
            return [
                ValidationResult(
                    id=r.id, session_id=r.session_id, version_id=r.version_id, check_family=r.check_family,
                    status=r.status, summary=r.summary, details=r.details, evidence_ref=r.evidence_ref,
                    created_at=r.created_at,
                )
                for r in rows
            ]


    # ── requirements ──────────────────────────────────────────

    async def add_guideline(self, guideline: GuidelineDocument) -> GuidelineDocument:
        data = guideline.model_dump(mode="json")
        async with self._sessions.begin() as db:
            db.add(GuidelineRow(**{**data, "created_at": guideline.created_at}))
        return guideline

    async def list_guidelines(self, session_id: str) -> list[GuidelineDocument]:
        async with self._sessions() as db:
            rows = await db.scalars(select(GuidelineRow).where(GuidelineRow.session_id == session_id)
                                    .order_by(GuidelineRow.created_at))
            return [GuidelineDocument(id=r.id, session_id=r.session_id, kind=r.kind, label=r.label, text=r.text,
                                      rules=r.rules, notes=r.notes, created_at=r.created_at) for r in rows]

    async def delete_guideline(self, session_id: str, guideline_id: str) -> bool:
        async with self._sessions.begin() as db:
            result = await db.execute(delete(GuidelineRow).where(
                GuidelineRow.id == guideline_id, GuidelineRow.session_id == session_id))
            return result.rowcount > 0

    async def add_requirement_set(self, requirement_set: RequirementSet) -> RequirementSet:
        data = requirement_set.model_dump(mode="json")
        async with self._sessions.begin() as db:
            db.add(RequirementSetRow(**{**data, "created_at": requirement_set.created_at}))
        return requirement_set

    async def list_requirement_sets(self, session_id: str) -> list[RequirementSet]:
        async with self._sessions() as db:
            rows = await db.scalars(select(RequirementSetRow).where(RequirementSetRow.session_id == session_id)
                                    .order_by(RequirementSetRow.number))
            return [RequirementSet(
                id=r.id, session_id=r.session_id, run_id=r.run_id, number=r.number, journal_id=r.journal_id,
                article_type=r.article_type, overrides=r.overrides, rules=r.rules, resolutions=r.resolutions,
                sources=r.sources, summary=r.summary, created_at=r.created_at,
            ) for r in rows]

    # ── council reports ───────────────────────────────────────

    async def add_review(self, report: ReviewReport) -> ReviewReport:
        async with self._sessions.begin() as db:
            db.add(ReviewReportRow(
                id=report.id, session_id=report.session_id, version_id=report.version_id, run_id=report.run_id,
                rubric_version=report.rubric_version, content_hash=report.content_hash, available=report.available,
                overall=report.overall, passed=report.passed, report=report.model_dump(mode="json"),
                created_at=report.created_at,
            ))
        return report

    async def get_review(self, session_id: str, review_id: str) -> Optional[ReviewReport]:
        async with self._sessions() as db:
            row = await db.get(ReviewReportRow, review_id)
            return ReviewReport.model_validate(row.report) if row and row.session_id == session_id else None

    async def list_reviews(self, session_id: str) -> list[ReviewReport]:
        async with self._sessions() as db:
            rows = await db.scalars(select(ReviewReportRow).where(ReviewReportRow.session_id == session_id)
                                    .order_by(ReviewReportRow.created_at))
            return [ReviewReport.model_validate(r.report) for r in rows]

    async def find_review(self, session_id: str, content_hash: str, rubric_version: str) -> Optional[ReviewReport]:
        async with self._sessions() as db:
            row = await db.scalar(select(ReviewReportRow).where(
                ReviewReportRow.session_id == session_id, ReviewReportRow.content_hash == content_hash,
                ReviewReportRow.rubric_version == rubric_version, ReviewReportRow.available.is_(True),
            ).order_by(ReviewReportRow.created_at.desc()).limit(1))
            return ReviewReport.model_validate(row.report) if row else None

# ── row ⇄ model mapping ───────────────────────────────────────


def _session_row(session: Session) -> SessionRow:
    return SessionRow(
        id=session.id, title=session.title, journal_id=session.journal_id,
        article_type=session.article_type, status=session.status.value,
        active_run_id=session.active_run_id, current_version_id=session.current_version_id,
        created_at=session.created_at, updated_at=session.updated_at,
    )


def _session(row: SessionRow) -> Session:
    return Session(
        id=row.id, title=row.title, journal_id=row.journal_id, article_type=row.article_type,
        status=row.status, active_run_id=row.active_run_id, current_version_id=row.current_version_id,
        created_at=row.created_at, updated_at=row.updated_at,
    )


def _version(row: DocumentVersionRow) -> DocumentVersion:
    return DocumentVersion(
        id=row.id, session_id=row.session_id, number=row.number, kind=row.kind, parent_id=row.parent_id,
        journal_id=row.journal_id, article_type=row.article_type, summary=row.summary,
        artifacts=row.artifacts, compiled=row.compiled, validation_passed=row.validation_passed,
        error_count=row.error_count, warning_count=row.warning_count, created_by_stage=row.created_by_stage,
        changed_sections=row.changed_sections or [], created_at=row.created_at,
    )


def _run(row: WorkflowRunRow) -> WorkflowRun:
    return WorkflowRun(
        id=row.id, session_id=row.session_id, status=row.status, current_stage=row.current_stage,
        options=row.options, stages=row.stages, base_version_id=row.base_version_id,
        final_version_id=row.final_version_id, outcome=row.outcome, error=row.error,
        created_at=row.created_at, updated_at=row.updated_at,
    )


def _decision_row(decision: Decision) -> DecisionRow:
    return DecisionRow(
        id=decision.id, session_id=decision.session_id, run_id=decision.run_id, stage=decision.stage,
        key=decision.key, kind=decision.kind, status=decision.status.value,
        request=decision.model_dump(mode="json", include=_REQUEST_FIELDS),
        answer=decision.answer, answered_by=decision.answered_by,
        created_at=decision.created_at, answered_at=decision.answered_at,
    )


def _decision(row: DecisionRow) -> Decision:
    return Decision(
        id=row.id, session_id=row.session_id, run_id=row.run_id, stage=row.stage, key=row.key, kind=row.kind,
        status=row.status, answer=row.answer, answered_by=row.answered_by,
        created_at=row.created_at, answered_at=row.answered_at, **row.request,
    )
