"""
workflow.py — Full workflow runs and their decisions (REST)
==============================================================
POST /sessions/{id}/workflow             start a run (options: autopilot, humanisation, revision rounds,
                                         your own requirements)
GET  /sessions/{id}/workflow             the latest run (status, stage timeline, final version) or null
POST /sessions/{id}/workflow/stop        stop the active run
GET  /sessions/{id}/decisions            decisions of the latest run (?pending=true: waiting for you)
POST /sessions/{id}/decisions            answer them → the run continues
GET  /sessions/{id}/versions/{vid}/ledger  which checks passed for that exact version

Runs go on in the background; their events stream over /ws/agent/{id}
(commands "workflow" and "decide" there do the same as these POSTs).
"""

from typing import Optional

from fastapi import APIRouter
from pydantic import BaseModel, Field

from app.api.dependencies import WorkspaceDep
from app.decisions import Decision
from app.validation import ValidationResult
from app.workflow.models import WorkflowRun

router = APIRouter(prefix="/sessions/{session_id}", tags=["Workflow"])


class WorkflowRequest(BaseModel):
    autopilot: Optional[bool] = None
    humanisation: Optional[bool] = None
    max_revision_rounds: Optional[int] = Field(default=None, ge=0, le=5)
    instructions: Optional[str] = Field(default=None, max_length=4000,
                                        description="Your own requirements, e.g. 'at most 12 pages'")


class DecideRequest(BaseModel):
    answers: dict[str, Optional[str]] = Field(description="decision id → option id or text (null / missing = skip)")


@router.post("/workflow", response_model=WorkflowRun, status_code=202)
async def start_workflow(session_id: str, workspace: WorkspaceDep,
                         request: Optional[WorkflowRequest] = None) -> WorkflowRun:
    """Start the run (it continues in the background); options not given use the configured defaults."""
    return await workspace.workflow.start(session_id, **(request.model_dump(exclude_none=True) if request else {}))


@router.get("/workflow", response_model=Optional[WorkflowRun])
async def latest_workflow(session_id: str, workspace: WorkspaceDep) -> Optional[WorkflowRun]:
    return await workspace.workflow.latest(session_id)


@router.post("/workflow/stop", response_model=WorkflowRun)
async def stop_workflow(session_id: str, workspace: WorkspaceDep) -> WorkflowRun:
    return await workspace.workflow.stop(session_id)


@router.get("/decisions", response_model=list[Decision])
async def list_decisions(session_id: str, workspace: WorkspaceDep, pending: bool = False) -> list[Decision]:
    return await workspace.workflow.decisions(session_id, pending_only=pending)


@router.post("/decisions", response_model=WorkflowRun, status_code=202)
async def answer_decisions(session_id: str, request: DecideRequest, workspace: WorkspaceDep) -> WorkflowRun:
    return await workspace.workflow.decide(session_id, request.answers)


@router.get("/versions/{version_id}/ledger", response_model=list[ValidationResult])
async def version_ledger(session_id: str, version_id: str, workspace: WorkspaceDep) -> list[ValidationResult]:
    return await workspace.workflow.ledger(session_id, version_id)
