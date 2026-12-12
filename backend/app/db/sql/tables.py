"""
tables.py — SQLAlchemy table models (PostgreSQL)
===================================================
The database shape of sessions, chat messages, document versions, workflow
runs, decisions, the validation ledger, guidelines and requirement sets.
Application code never sees these classes: the repository converts them
to and from the Pydantic models in `app.db.models`.

Every change here needs an Alembic migration (`make migration name=...`);
`make db-check` fails when the models and the migrations disagree.

Constraint names follow PostgreSQL's own defaults so a database built by
the migrations is identical to one created by the original raw-SQL schema.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, MetaData, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "pk": "%(table_name)s_pkey",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "ck": "%(table_name)s_%(constraint_name)s_check",
}

EMPTY_JSON = text("'{}'::jsonb")
EMPTY_JSON_LIST = text("'[]'::jsonb")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class SessionRow(Base):
    __tablename__ = "workspace_sessions"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    journal_id: Mapped[str] = mapped_column(Text)
    article_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    active_run_id: Mapped[Optional[str]] = mapped_column(Text)
    current_version_id: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ChatMessageRow(Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index("chat_messages_session_idx", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DocumentVersionRow(Base):
    __tablename__ = "document_versions"
    __table_args__ = (UniqueConstraint("session_id", "number"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(Text)
    parent_id: Mapped[Optional[str]] = mapped_column(Text)
    journal_id: Mapped[str] = mapped_column(Text)
    article_type: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, server_default=text("''"))
    artifacts: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    compiled: Mapped[Optional[bool]] = mapped_column(Boolean)
    validation_passed: Mapped[Optional[bool]] = mapped_column(Boolean)
    error_count: Mapped[Optional[int]] = mapped_column(Integer)
    warning_count: Mapped[Optional[int]] = mapped_column(Integer)
    created_by_stage: Mapped[Optional[str]] = mapped_column(Text)
    changed_sections: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WorkflowRunRow(Base):
    __tablename__ = "workflow_runs"
    __table_args__ = (Index("workflow_runs_session_idx", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(Text)
    current_stage: Mapped[Optional[str]] = mapped_column(Text)
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    base_version_id: Mapped[Optional[str]] = mapped_column(Text)
    final_version_id: Mapped[Optional[str]] = mapped_column(Text)
    outcome: Mapped[str] = mapped_column(Text, server_default=text("''"))
    error: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DecisionRow(Base):
    __tablename__ = "decisions"
    __table_args__ = (Index("decisions_run_idx", "run_id", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    run_id: Mapped[str] = mapped_column(Text, ForeignKey("workflow_runs.id", ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(Text)
    key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # the request as asked (prompt, options, recommendation, ...) — shown again, never queried
    request: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    answer: Mapped[Optional[str]] = mapped_column(Text)
    answered_by: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    answered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class ValidationResultRow(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("validation_results_version_idx", "version_id", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    version_id: Mapped[str] = mapped_column(Text, ForeignKey("document_versions.id", ondelete="CASCADE"))
    check_family: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, server_default=text("''"))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    evidence_ref: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GuidelineRow(Base):
    __tablename__ = "guidelines"
    __table_args__ = (Index("guidelines_session_idx", "session_id", "created_at"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(Text)
    label: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    notes: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RequirementSetRow(Base):
    __tablename__ = "requirement_sets"
    __table_args__ = (UniqueConstraint("session_id", "number"),)

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    run_id: Mapped[Optional[str]] = mapped_column(Text)
    number: Mapped[int] = mapped_column(Integer)
    journal_id: Mapped[str] = mapped_column(Text)
    article_type: Mapped[str] = mapped_column(Text)
    overrides: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=EMPTY_JSON)
    rules: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    resolutions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    sources: Mapped[list[str]] = mapped_column(JSONB, server_default=EMPTY_JSON_LIST)
    summary: Mapped[str] = mapped_column(Text, server_default=text("''"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReviewReportRow(Base):
    __tablename__ = "review_reports"
    __table_args__ = (Index("review_reports_session_idx", "session_id", "created_at"),
                      Index("review_reports_content_idx", "session_id", "content_hash"))

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    session_id: Mapped[str] = mapped_column(Text, ForeignKey("workspace_sessions.id", ondelete="CASCADE"))
    version_id: Mapped[str] = mapped_column(Text, ForeignKey("document_versions.id", ondelete="CASCADE"))
    run_id: Mapped[Optional[str]] = mapped_column(Text)
    rubric_version: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    available: Mapped[bool] = mapped_column(Boolean)
    overall: Mapped[Optional[float]] = mapped_column(Float)
    passed: Mapped[Optional[bool]] = mapped_column(Boolean)
    report: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
