"""
models.py — Persistent records (PostgreSQL metadata; files live in storage)
==============================================================================
    Session ──< ChatMessage        the conversation in the workspace
       └────< DocumentVersion      V1 original → V2 formatted → V3 edited → ...

Versions are immutable: every meaningful change creates a new one with a
parent link (lineage), and a validation result belongs to exactly one
version (architecture §3, §13).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _id() -> str:
    return str(uuid.uuid4())


class SessionStatus(str, Enum):
    IDLE = "idle"                      # no run yet / nothing happening
    RUNNING = "running"                # the agent is working
    AWAITING_INPUT = "awaiting_input"  # the agent asked the user something
    COMPLETED = "completed"            # last run finished
    FAILED = "failed"                  # last run crashed


class Session(BaseModel):
    id: str = Field(default_factory=_id)
    title: str
    journal_id: str
    article_type: str
    status: SessionStatus = SessionStatus.IDLE
    active_run_id: Optional[str] = None  # LangGraph thread awaiting input / running
    current_version_id: Optional[str] = None
    created_at: datetime = Field(default_factory=_now)
    updated_at: datetime = Field(default_factory=_now)


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    EVENT = "event"  # progress / system notes shown in the chat


class ChatMessage(BaseModel):
    id: str = Field(default_factory=_id)
    session_id: str
    role: MessageRole
    content: str
    data: dict[str, Any] = Field(default_factory=dict)  # questions, report summary, version id, ...
    created_at: datetime = Field(default_factory=_now)


class VersionKind(str, Enum):
    ORIGINAL = "original"    # the uploaded paper (immutable source of truth)
    FORMATTED = "formatted"  # produced by the Formatting Agent
    EDITED = "edited"        # LaTeX edited by the user and recompiled
    REVISED = "revised"      # targeted edits by the Revision Agent (workflow)
    HUMANISED = "humanised"  # opt-in readability pass (workflow)
    FINAL = "final"          # approved by the user at the end of the workflow


class ArtifactRef(BaseModel):
    bucket: str
    key: str
    content_type: str


class DocumentVersion(BaseModel):
    id: str = Field(default_factory=_id)
    session_id: str
    number: int  # 1-based, per session
    kind: VersionKind
    parent_id: Optional[str] = None
    journal_id: str
    article_type: str
    summary: str = ""
    artifacts: dict[str, ArtifactRef] = Field(default_factory=dict)  # 'source', 'manuscript', 'tex', 'pdf', 'report'
    compiled: Optional[bool] = None
    validation_passed: Optional[bool] = None
    error_count: Optional[int] = None
    warning_count: Optional[int] = None
    created_by_stage: Optional[str] = None  # workflow stage that produced it (None: chat run, upload, edit)
    changed_sections: list[str] = Field(default_factory=list)  # parts that differ from the parent version
    created_at: datetime = Field(default_factory=_now)
