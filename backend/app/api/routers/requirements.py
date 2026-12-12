"""
requirements.py — A paper's journal guidelines and approved requirements (REST)
==================================================================================
GET    /sessions/{id}/guidelines              the paper's guideline documents and the rules found in them
POST   /sessions/{id}/guidelines              add guidelines: {"text": ..., "label"?} or {"url": ...}
POST   /sessions/{id}/guidelines/file         add guidelines from a PDF or text file (multipart)
DELETE /sessions/{id}/guidelines/{gid}        remove one
GET    /sessions/{id}/requirements            approved requirement sets, newest first (v3, v2, v1)

Guidelines are read when added; the workflow's Requirements stage uses
their rules, resolves conflicts with the user and stores an approved set.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field, model_validator

from app.api.dependencies import WorkspaceDep
from app.requirements.models import GuidelineDocument, GuidelineKind, RequirementSet, SourcedRule

router = APIRouter(prefix="/sessions/{session_id}", tags=["Requirements"])

_MAX_FILE_BYTES = 20_000_000


class GuidelineRequest(BaseModel):
    text: Optional[str] = Field(default=None, description="Guidelines pasted as text")
    url: Optional[str] = Field(default=None, description="A public web page (or PDF) with the guidelines")
    label: Optional[str] = Field(default=None, max_length=200, description="Name shown for pasted text")

    @model_validator(mode="after")
    def one_source(self) -> "GuidelineRequest":
        if bool(self.text and self.text.strip()) == bool(self.url and self.url.strip()):
            raise ValueError("Give either 'text' or 'url'.")
        return self


class GuidelineView(BaseModel):
    """A guideline document without its full text."""

    id: str
    kind: GuidelineKind
    label: str
    chars: int
    excerpt: str
    rules: list[SourcedRule]
    notes: list[str]
    created_at: datetime

    @classmethod
    def of(cls, guideline: GuidelineDocument) -> "GuidelineView":
        excerpt = " ".join(guideline.text.split())[:280]
        return cls(id=guideline.id, kind=guideline.kind, label=guideline.label, chars=len(guideline.text),
                   excerpt=excerpt, rules=guideline.rules, notes=guideline.notes, created_at=guideline.created_at)


@router.get("/guidelines", response_model=list[GuidelineView])
async def list_guidelines(session_id: str, workspace: WorkspaceDep) -> list[GuidelineView]:
    return [GuidelineView.of(g) for g in await workspace.requirements.guidelines(session_id)]


@router.post("/guidelines", response_model=GuidelineView, status_code=201)
async def add_guideline(session_id: str, request: GuidelineRequest, workspace: WorkspaceDep) -> GuidelineView:
    if request.url:
        return GuidelineView.of(await workspace.requirements.add_url(session_id, request.url))
    return GuidelineView.of(await workspace.requirements.add_text(session_id, request.text or "", request.label))


@router.post("/guidelines/file", response_model=GuidelineView, status_code=201)
async def add_guideline_file(session_id: str, workspace: WorkspaceDep,
                             file: Annotated[UploadFile, File()]) -> GuidelineView:
    data = await file.read(_MAX_FILE_BYTES + 1)
    if len(data) > _MAX_FILE_BYTES:
        raise HTTPException(status_code=413, detail=f"The file is larger than {_MAX_FILE_BYTES // 1_000_000} MB")
    return GuidelineView.of(await workspace.requirements.add_file(session_id, file.filename or "guidelines", data))


@router.delete("/guidelines/{guideline_id}", status_code=204)
async def delete_guideline(session_id: str, guideline_id: str, workspace: WorkspaceDep) -> None:
    await workspace.requirements.remove(session_id, guideline_id)


@router.get("/requirements", response_model=list[RequirementSet])
async def list_requirement_sets(session_id: str, workspace: WorkspaceDep) -> list[RequirementSet]:
    return await workspace.requirements.requirement_sets(session_id)
