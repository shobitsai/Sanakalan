"""
agent_ws.py — Live Formatting Agent runs over a WebSocket
============================================================
Client → {"command": "run", "instructions"?, "journal_id"?, "article_type"?}
         {"command": "answer", "answers": {question_id: answer | null}}
         {"command": "workflow", "autopilot"?, "humanisation"?, "max_revision_rounds"?, "instructions"?}  full workflow
         {"command": "decide", "answers": {decision_id: answer | null}}
         {"command": "stop_workflow"}
Server → WorkspaceEvent JSON: {"type": status|warning|questions|version|stage|decisions|done|error, "message", "data"}

The socket only starts runs and forwards their events; runs live in the
workspace, so a disconnect (reload, closed tab) does not stop them and a
reconnecting client first receives the events of the run in progress.
"""

import asyncio
import contextlib
import logging

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from app.api.dependencies import WorkspaceDep
from app.documents.errors import DocumentError
from app.formatting.errors import FormattingError
from app.journals.errors import JournalError
from app.services.errors import SessionNotFoundError, WorkspaceError
from app.services.workspace import Workspace

logger = logging.getLogger(__name__)
router = APIRouter(tags=["WebSockets"])

# Errors the user can act on — reported to the client, the socket stays open
_USER_ERRORS = (WorkspaceError, JournalError, DocumentError, FormattingError, ValidationError)
_WORKFLOW_OPTIONS = ("autopilot", "humanisation", "max_revision_rounds", "instructions")


async def _forward_events(websocket: WebSocket, workspace: Workspace, session_id: str) -> None:
    async for event in workspace.runs.events(session_id):
        await websocket.send_json(event.model_dump(mode="json"))


async def _handle_command(workspace: Workspace, session_id: str, data: dict) -> None:
    command = data.get("command")
    if command == "run":
        await workspace.runs.start(session_id, data.get("instructions", ""), data.get("journal_id"), data.get("article_type"))
    elif command == "answer":
        await workspace.runs.answer(session_id, data.get("answers") or {})
    elif command == "workflow":
        options = {key: data[key] for key in _WORKFLOW_OPTIONS if data.get(key) is not None}
        await workspace.workflow.start(session_id, **options)
    elif command == "decide":
        await workspace.workflow.decide(session_id, data.get("answers") or {})
    elif command == "stop_workflow":
        await workspace.workflow.stop(session_id)
    else:
        raise WorkspaceError(f"Unknown command '{command}'")


@router.websocket("/agent/{session_id}")
async def agent_websocket(websocket: WebSocket, session_id: str, workspace: WorkspaceDep) -> None:
    await websocket.accept()
    try:
        await workspace.sessions.get(session_id)
    except SessionNotFoundError:
        await websocket.send_json({"type": "error", "message": "Session not found", "data": {}})
        await websocket.close()
        return

    forwarder = asyncio.create_task(_forward_events(websocket, workspace, session_id))
    try:
        while True:
            data = await websocket.receive_json()
            try:
                await _handle_command(workspace, session_id, data)
            except _USER_ERRORS as exc:
                await websocket.send_json({"type": "error", "message": str(exc), "data": {}})
    except WebSocketDisconnect:
        logger.info("WebSocket disconnected for session %s (its run, if any, continues)", session_id)
    finally:
        forwarder.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await forwarder
