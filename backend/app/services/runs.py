"""
runs.py — Formatting Agent runs in a session
===============================================
start → (questions → answers)* → done. The agent graph reasons; this
service records the conversation, session status and the resulting
immutable FORMATTED version.

`start`/`answer` check the request, then run the agent in a background
task that publishes to the RunEventBroker — a run keeps going when the
client disconnects. Subscribe with `events`, or await `wait`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import AsyncIterator, Optional

from app.agent import AgentEvent, Answers, FormattingAgent, Question
from app.agent.state import FormattingState, manuscript_of, report_of
from app.db.models import DocumentVersion, MessageRole, SessionStatus, VersionKind
from app.requirements.ports import RequirementsRepository
from app.services.chat import ChatLog
from app.services.errors import (
    NoDocumentError,
    NotAwaitingInputError,
    RunInProgressError,
    WorkflowInProgressError,
    WorkspaceError,
)
from app.services.events import WorkspaceEvent
from app.services.run_events import RunEventBroker
from app.services.sessions import SessionService
from app.validation import ValidationReport
from app.versions import MEDIA_TYPES, PDF, TEX, VersionFile, VersionStore
from app.workflow.ports import WorkflowRepository

logger = logging.getLogger(__name__)

# Events after which the run waits (questions) or is over
TERMINAL_EVENTS = frozenset({"questions", "done", "error"})
INTERRUPTED = "The run was interrupted before it finished — send a message to run it again."


def report_summary(report: Optional[ValidationReport]) -> dict:
    if report is None:
        return {}
    return {"passed": report.passed, "errors": report.error_count, "warnings": report.warning_count}


class FormattingRunService:
    def __init__(
        self,
        sessions: SessionService,
        versions: VersionStore,
        agent: FormattingAgent,
        chat: ChatLog,
        events: Optional[RunEventBroker] = None,
        workflows: Optional[WorkflowRepository] = None,
        requirements: Optional[RequirementsRepository] = None,
    ) -> None:
        self._sessions = sessions
        self._versions = versions
        self._agent = agent
        self._chat = chat
        self._events = events or RunEventBroker()  # shared with workflow runs: one stream per session
        self._workflows = workflows  # a session runs one thing at a time
        self._requirements = requirements  # the paper's approved requirements, if any
        self._tasks: dict[str, asyncio.Task[None]] = {}

    async def start(
        self,
        session_id: str,
        instructions: str = "",
        journal_id: Optional[str] = None,
        article_type: Optional[str] = None,
    ) -> str:
        """Start the Formatting Agent on the latest version of the paper; returns the run id."""
        self._ensure_idle(session_id)
        await self._ensure_no_workflow(session_id)
        session = await self._sessions.get(session_id)
        if journal_id and (journal_id, article_type) != (session.journal_id, session.article_type):
            session = await self._sessions.select_journal(session_id, journal_id, article_type)
        base = await self._versions.latest(session_id)
        if base is None:
            raise NoDocumentError()

        run_id = str(uuid.uuid4())
        await self._sessions.update(session_id, status=SessionStatus.RUNNING, active_run_id=run_id)
        await self._chat.say(session_id, MessageRole.USER, instructions or f"Format my paper for {session.journal_id}.",
                             journal_id=session.journal_id, article_type=session.article_type)
        initial: FormattingState = {
            "session_id": session_id,
            "base_version_id": base.id,
            "journal_id": session.journal_id,
            "article_type": session.article_type,
            "instructions": instructions,
            "overrides": await self._approved_overrides(session_id, session.journal_id, session.article_type),
            "manuscript": (await self._versions.read_manuscript(base)).model_dump(mode="json"),
            "base_formatted": base.kind != VersionKind.ORIGINAL and (base.journal_id, base.article_type)
                              == (session.journal_id, session.article_type),
        }
        self._launch(session_id, run_id, self._agent.start(run_id, initial))
        return run_id

    async def _approved_overrides(self, session_id: str, journal_id: str, article_type: str) -> dict:
        """The latest requirements approved in a workflow run, if they were for this journal and article type."""
        if self._requirements is None:
            return {}
        latest = await self._requirements.latest_requirement_set(session_id)
        if latest is None or (latest.journal_id, latest.article_type) != (journal_id, article_type):
            return {}
        return dict(latest.overrides)

    async def answer(self, session_id: str, answers: Answers) -> str:
        """Resume the run that is waiting for the user's answers; returns the run id."""
        self._ensure_idle(session_id)
        session = await self._sessions.get(session_id)
        if session.status != SessionStatus.AWAITING_INPUT or not session.active_run_id:
            raise NotAwaitingInputError()
        given = sum(1 for value in answers.values() if value)
        await self._chat.say(session_id, MessageRole.USER, f"Answered {given} question(s).", answers=answers)
        await self._sessions.update(session_id, status=SessionStatus.RUNNING)
        run_id = session.active_run_id
        self._launch(session_id, run_id, self._agent.resume(run_id, answers))
        return run_id

    def events(self, session_id: str) -> AsyncIterator[WorkspaceEvent]:
        """Live events of this session's runs (catching up on the one in progress)."""
        return self._events.subscribe(session_id)

    async def wait(self, session_id: str) -> list[WorkspaceEvent]:
        """Wait until the current step of the run ends (questions, done or error); its events."""
        task = self._tasks.get(session_id)
        if task is not None:
            await asyncio.shield(task)  # the caller giving up must not cancel the run
        return self._events.history(session_id)

    async def cancel(self, session_id: str) -> None:
        """Stop the session's run, if one is in progress (e.g. the session is being deleted)."""
        task = self._tasks.get(session_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._events.forget(session_id)

    async def recover_interrupted(self) -> None:
        """At startup: chat runs that were in progress when the server stopped cannot continue.

        (Sessions running a workflow have no active_run_id; the workflow service resumes those.)
        """
        for session in await self._sessions.with_status(SessionStatus.RUNNING):
            if session.active_run_id:
                await self._mark_interrupted(session.id)

    async def aclose(self) -> None:
        """Shutdown: stop every run (each is marked interrupted)."""
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def pending_questions(self, session_id: str) -> list[Question]:
        session = await self._sessions.get(session_id)
        if session.status != SessionStatus.AWAITING_INPUT or not session.active_run_id:
            return []
        return await self._agent.pending_questions(session.active_run_id)

    def busy(self, session_id: str) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    def _ensure_idle(self, session_id: str) -> None:
        if self.busy(session_id):
            raise RunInProgressError()

    async def _ensure_no_workflow(self, session_id: str) -> None:
        if self._workflows is not None:
            run = await self._workflows.latest_run(session_id)
            if run is not None and run.status.active:
                raise WorkflowInProgressError()

    def _launch(self, session_id: str, run_id: str, agent_events: AsyncIterator[AgentEvent]) -> None:
        self._events.begin(session_id)
        task = asyncio.create_task(self._publish(session_id, run_id, agent_events), name=f"formatting-run-{run_id}")
        self._tasks[session_id] = task
        task.add_done_callback(lambda done: self._tasks.pop(session_id, None) if self._tasks.get(session_id) is done else None)

    async def _publish(self, session_id: str, run_id: str, agent_events: AsyncIterator[AgentEvent]) -> None:
        try:
            async for event in self._drive(session_id, run_id, agent_events):
                self._events.publish(session_id, event)
        except asyncio.CancelledError:
            await self._mark_interrupted(session_id)
            self._events.publish(session_id, WorkspaceEvent(type="error", message=INTERRUPTED))
            raise
        finally:
            self._events.finish(session_id)

    async def _mark_interrupted(self, session_id: str) -> None:
        try:
            await self._sessions.update(session_id, status=SessionStatus.FAILED, active_run_id=None)
            await self._chat.say(session_id, MessageRole.ASSISTANT, INTERRUPTED, error=True)
        except WorkspaceError:
            pass  # the session was deleted meanwhile

    async def _drive(self, session_id: str, run_id: str, events: AsyncIterator[AgentEvent]) -> AsyncIterator[WorkspaceEvent]:
        """Forward agent events; persist what happens at the end of each step."""
        try:
            async for event in events:
                if event.type == "questions":
                    await self._sessions.update(session_id, status=SessionStatus.AWAITING_INPUT)
                    await self._chat.say(session_id, MessageRole.ASSISTANT, event.message, **event.data)
                    yield WorkspaceEvent(type="questions", message=event.message, data=event.data)
                elif event.type == "done":
                    version = await self._store_result(session_id, run_id)
                    if version is not None:
                        yield WorkspaceEvent(type="version", message=f"Created version {version.number}.",
                                             data={"version": version.model_dump(mode="json")})
                    yield WorkspaceEvent(type="done", message=event.message,
                                         data={"version_id": version.id if version else None})
                else:
                    yield WorkspaceEvent(type=event.type, message=event.message, data=event.data)
        except Exception as exc:
            logger.exception("Formatting run %s failed", run_id)
            await self._sessions.update(session_id, status=SessionStatus.FAILED, active_run_id=None)
            await self._chat.say(session_id, MessageRole.ASSISTANT, f"Something went wrong: {exc}", error=True)
            yield WorkspaceEvent(type="error", message=str(exc))

    async def _store_result(self, session_id: str, run_id: str) -> Optional[DocumentVersion]:
        """The run's result as a new FORMATTED version — or none when the message changed nothing."""
        state = await self._agent.state(run_id)
        if state.get("unchanged"):
            await self._sessions.update(session_id, status=SessionStatus.COMPLETED, active_run_id=None)
            await self._chat.say(session_id, MessageRole.ASSISTANT, state.get("summary", ""), unchanged=True)
            return None
        report = report_of(state)
        files = [VersionFile(TEX, "paper.tex", state["latex_source"].encode("utf-8"), MEDIA_TYPES[TEX])]
        if state.get("pdf"):
            files.append(VersionFile(PDF, "paper.pdf", state["pdf"], MEDIA_TYPES[PDF]))
        version = await self._versions.create(
            session_id, VersionKind.FORMATTED, state["journal_id"], state["article_type"], manuscript_of(state),
            files=tuple(files), parent_id=state.get("base_version_id"), summary=state.get("summary", ""),
            compiled=state.get("compiled"), report=report,
        )
        await self._sessions.update(session_id, status=SessionStatus.COMPLETED, active_run_id=None,
                                    current_version_id=version.id)
        await self._chat.say(session_id, MessageRole.ASSISTANT, state.get("summary", ""),
                             version_id=version.id, validation=report_summary(report), edits=state.get("edits", []))
        return version
