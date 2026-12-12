"""
workflow.py — Full workflow runs in a session
================================================
start → (decisions → answers)* → done. The workflow graph orchestrates the
stages; this service records what happens:

* the WorkflowRun (status, per-stage timeline, final version)
* every decision asked and answered — by the user or by autopilot
* session status / current version, and a line in the chat

Like Formatting Agent runs, a workflow runs in a background task and
publishes WorkspaceEvents to the session's RunEventBroker (shared with the
chat runs, so one socket shows both). A run paused on decisions lives in
the checkpoint; `recover` continues runs a restart interrupted.

A session has one thing in progress at a time: a workflow does not start
while a chat run is busy or waiting for answers, and vice versa
(FormattingRunService checks for an active workflow).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Optional

from app.db.models import MessageRole, SessionStatus
from app.decisions import Decision, DecisionAnswers, DecisionRepository, DecisionRequest, DecisionStatus
from app.services.chat import ChatLog
from app.services.errors import (
    AwaitingAnswersError,
    InvalidDecisionAnswerError,
    NoDocumentError,
    NotAwaitingDecisionsError,
    NoWorkflowRunError,
    RunInProgressError,
    UnknownDecisionError,
    VersionNotFoundError,
    WorkflowInProgressError,
    WorkspaceError,
)
from app.services.events import WorkspaceEvent
from app.services.run_events import RunEventBroker
from app.services.runs import FormattingRunService
from app.services.sessions import SessionService
from app.validation import ValidationLedger, ValidationResult
from app.versions import VersionStore
from app.workflow.graph import WorkflowGraph
from app.workflow.models import StageStatus, WorkflowEvent, WorkflowOptions, WorkflowRun, WorkflowStatus
from app.workflow.ports import WorkflowRepository

logger = logging.getLogger(__name__)

INTERRUPTED = "The workflow could not continue after a restart — run it again."
STOPPED = "Workflow stopped."


def _now() -> datetime:
    return datetime.now(timezone.utc)


class WorkflowService:
    def __init__(
        self,
        sessions: SessionService,
        versions: VersionStore,
        chat: ChatLog,
        graph: WorkflowGraph,
        runs: WorkflowRepository,
        decisions: DecisionRepository,
        ledger: ValidationLedger,
        chat_runs: FormattingRunService,
        events: RunEventBroker,
        default_options: WorkflowOptions,
    ) -> None:
        self._sessions = sessions
        self._versions = versions
        self._chat = chat
        self._graph = graph
        self._runs = runs
        self._decisions = decisions
        self._ledger = ledger
        self._chat_runs = chat_runs
        self._events = events
        self._default_options = default_options
        self._tasks: dict[str, asyncio.Task[None]] = {}  # session id → the run's current step

    # ── use cases ─────────────────────────────────────────────

    async def start(self, session_id: str, **overrides: Any) -> WorkflowRun:
        """Run the full workflow on the paper as it stands (latest version); overrides: WorkflowOptions fields."""
        session = await self._sessions.get(session_id)
        if self._chat_runs.busy(session_id):
            raise RunInProgressError()
        if session.status == SessionStatus.AWAITING_INPUT and session.active_run_id:
            raise AwaitingAnswersError()
        latest = await self._runs.latest_run(session_id)
        if latest is not None and latest.status.active:
            raise WorkflowInProgressError()
        base = await self._versions.latest(session_id)
        if base is None:
            raise NoDocumentError()

        options = WorkflowOptions.model_validate({**self._default_options.model_dump(), **overrides})
        run = await self._runs.add_run(WorkflowRun(
            session_id=session_id, options=options, stages=self._graph.stage_records(), base_version_id=base.id,
        ))
        await self._sessions.update(session_id, status=SessionStatus.RUNNING, active_run_id=None)
        request = "Run the full workflow" + (" on autopilot." if options.autopilot else ".")
        if options.instructions.strip():
            request += f"\n\nMy requirements: {options.instructions.strip()}"
        await self._chat.say(session_id, MessageRole.USER, request, workflow_run_id=run.id)
        self._launch(run, self._graph.start(run.id, {
            "run_id": run.id, "session_id": session_id, "journal_id": session.journal_id,
            "article_type": session.article_type, "options": options.model_dump(mode="json"),
            "base_version_id": base.id, "current_version_id": base.id, "revision_rounds": 0,
        }))
        return run

    async def decide(self, session_id: str, answers: dict[str, Optional[str]]) -> WorkflowRun:
        """Answer the decisions the run is waiting for (decision id → option id / text; missing = skipped)."""
        run = await self.latest(session_id)
        if run is None or run.status != WorkflowStatus.AWAITING_INPUT or self._busy(session_id):
            raise NotAwaitingDecisionsError()
        pending = await self._decisions.list_decisions(session_id, run.id, DecisionStatus.PENDING)
        known = {d.id for d in pending}
        unknown = [decision_id for decision_id in answers if decision_id not in known]
        if unknown:
            raise UnknownDecisionError(unknown)
        resolved = [d.resolved(answers.get(d.id), "user") for d in pending]
        for decision in resolved:
            _check_answer(decision)
        for decision in resolved:
            await self._decisions.save_decision(decision)

        run = await self._runs.update_run(run.id, status=WorkflowStatus.RUNNING)
        await self._sessions.update(session_id, status=SessionStatus.RUNNING)
        given = sum(1 for d in resolved if d.status == DecisionStatus.ANSWERED)
        await self._chat.say(session_id, MessageRole.USER, f"Answered {given} decision(s).", workflow_run_id=run.id,
                             decision_ids=[d.id for d in resolved])  # the chat shows each question and answer
        self._launch(run, self._graph.resume(run.id, {d.key: d.answer for d in resolved}))
        return run

    async def stop(self, session_id: str) -> WorkflowRun:
        """Stop the active run (whatever it is doing); nothing it already created is removed."""
        run = await self.latest(session_id)
        if run is None or not run.status.active:
            raise NoWorkflowRunError() if run is None else NotAwaitingDecisionsError()
        task = self._tasks.get(session_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        run = await self._end(run, WorkflowStatus.STOPPED, "Stopped by you.")
        self._events.publish(session_id, WorkspaceEvent(type="done", message=STOPPED, data=_run_data(run)))
        return run

    def events(self, session_id: str) -> AsyncIterator[WorkspaceEvent]:
        """Live events of this session's runs (chat and workflow share one stream)."""
        return self._events.subscribe(session_id)

    async def wait(self, session_id: str) -> list[WorkspaceEvent]:
        """Wait until the run's current step ends (decisions, done or error); its events."""
        task = self._tasks.get(session_id)
        if task is not None:
            await asyncio.shield(task)  # the caller giving up must not cancel the run
        return self._events.history(session_id)

    async def latest(self, session_id: str) -> Optional[WorkflowRun]:
        await self._sessions.get(session_id)
        return await self._runs.latest_run(session_id)

    async def decisions(self, session_id: str, pending_only: bool = False) -> list[Decision]:
        """Decisions of the latest run (all, or the ones waiting for the user)."""
        run = await self.latest(session_id)
        if run is None:
            return []
        status = DecisionStatus.PENDING if pending_only else None
        return await self._decisions.list_decisions(session_id, run.id, status)

    async def ledger(self, session_id: str, version_id: str) -> list[ValidationResult]:
        """Which check families passed for this exact version."""
        version = await self._versions.get(version_id)
        if version is None or version.session_id != session_id:
            raise VersionNotFoundError(version_id)
        return await self._ledger.list_results(version_id)

    def busy(self, session_id: str) -> bool:
        return self._busy(session_id)

    async def recover(self) -> None:
        """At startup: continue runs a restart interrupted; runs that cannot continue are marked failed."""
        for status in (WorkflowStatus.RUNNING, WorkflowStatus.AWAITING_INPUT):
            for run in await self._runs.list_runs_with_status(status):
                try:
                    await self._recover(run)
                except Exception:
                    logger.exception("Could not recover workflow run %s", run.id)
        await self._release_finished()

    async def _release_finished(self) -> None:
        """Sessions a stop cut off while their run was being closed: the run is over, the session still busy."""
        for status in (SessionStatus.RUNNING, SessionStatus.AWAITING_INPUT):
            for session in await self._sessions.with_status(status):
                if session.active_run_id:
                    continue  # a chat run (the run service handles those)
                run = await self.latest(session.id)
                if run is None or run.status.active:
                    continue
                logger.info("Releasing session %s: its workflow run %s already ended", session.id, run.id)
                failed = run.status == WorkflowStatus.FAILED
                await self._sessions.update(session.id, status=SessionStatus.FAILED if failed else SessionStatus.COMPLETED)
                await self._chat.say(session.id, MessageRole.ASSISTANT, run.outcome or "Workflow finished.",
                                     workflow_run_id=run.id, version_id=run.final_version_id, error=failed)

    async def cancel(self, session_id: str) -> None:
        """Stop the session's run step, if any (e.g. the session is being deleted)."""
        task = self._tasks.get(session_id)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def aclose(self) -> None:
        """Shutdown: stop running steps. Their runs stay RUNNING and continue from the checkpoint at startup."""
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    # ── running ───────────────────────────────────────────────

    def _busy(self, session_id: str) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    async def _recover(self, run: WorkflowRun) -> None:
        if not await self._graph.has_checkpoint(run.id):
            await self._end(run, WorkflowStatus.FAILED, INTERRUPTED, error=INTERRUPTED)
            return
        if run.status == WorkflowStatus.RUNNING:
            logger.info("Continuing workflow run %s from its checkpoint", run.id)
            self._launch(run, self._graph.proceed(run.id))

    def _launch(self, run: WorkflowRun, events: AsyncIterator[WorkflowEvent]) -> None:
        session_id = run.session_id
        if self._busy(session_id):
            raise WorkflowInProgressError()
        self._events.begin(session_id)
        task = asyncio.create_task(self._publish(run, events), name=f"workflow-run-{run.id}")
        self._tasks[session_id] = task
        task.add_done_callback(lambda done: self._tasks.pop(session_id, None) if self._tasks.get(session_id) is done else None)

    async def _publish(self, run: WorkflowRun, events: AsyncIterator[WorkflowEvent]) -> None:
        session_id = run.session_id
        try:
            async for event in events:
                run = await self._record(run, event)
        except asyncio.CancelledError:
            raise  # stop / shutdown: the run's status is handled there
        except Exception as exc:
            logger.exception("Workflow run %s failed", run.id)
            try:
                run = await self._fail_stage(run)
                run = await self._end(run, WorkflowStatus.FAILED, f"Something went wrong: {exc}", error=str(exc))
                self._events.publish(session_id, WorkspaceEvent(type="error", message=run.outcome, data=_run_data(run)))
            except WorkspaceError:
                pass  # the session was deleted meanwhile
        finally:
            self._events.finish(session_id)

    async def _record(self, run: WorkflowRun, event: WorkflowEvent) -> WorkflowRun:
        """Persist what the event says happened, then forward it to the session's subscribers."""
        session_id = run.session_id
        if event.type == "stage":
            run = await self._record_stage(run, event)
            self._events.publish(session_id, WorkspaceEvent(type="stage", message=event.message,
                                                            data={**event.data, "run": run.model_dump(mode="json")}))
            if event.data.get("version_id"):
                version = await self._versions.get(event.data["version_id"])
                await self._sessions.update(session_id, current_version_id=version.id)
                self._events.publish(session_id, WorkspaceEvent(
                    type="version", message=f"Created version {version.number}.",
                    data={"version": version.model_dump(mode="json")}))
        elif event.type == "autopilot":
            for request, answer in _requests(event.data):
                decision = Decision(**request.model_dump(), session_id=session_id, run_id=run.id)
                await self._decisions.add_decision(decision.resolved(answer, "autopilot"))
            self._events.publish(session_id, WorkspaceEvent(type="status", message=event.message, data=event.data))
        elif event.type == "decisions":
            decisions = [await self._decisions.add_decision(Decision(**request.model_dump(), session_id=session_id,
                                                                     run_id=run.id))
                         for request, _ in _requests(event.data)]
            run = await self._runs.update_run(run.id, status=WorkflowStatus.AWAITING_INPUT)
            await self._sessions.update(session_id, status=SessionStatus.AWAITING_INPUT)
            await self._chat.say(session_id, MessageRole.ASSISTANT, event.message, workflow_run_id=run.id,
                                 decision_ids=[d.id for d in decisions])
            self._events.publish(session_id, WorkspaceEvent(type="decisions", message=event.message, data={
                "decisions": [d.model_dump(mode="json") for d in decisions], "run": run.model_dump(mode="json")}))
        elif event.type == "done":
            final = event.data.get("final_version_id")
            status = WorkflowStatus.COMPLETED if final else WorkflowStatus.STOPPED
            run = await self._end(run, status, event.message or "Workflow finished.", final_version_id=final)
            self._events.publish(session_id, WorkspaceEvent(type="done", message=run.outcome, data=_run_data(run)))
        else:
            self._events.publish(session_id, WorkspaceEvent(type=event.type, message=event.message, data=event.data))
        return run

    async def _record_stage(self, run: WorkflowRun, event: WorkflowEvent) -> WorkflowRun:
        name, status = event.data["stage"], StageStatus(event.data["status"])
        stages = [s.model_copy(deep=True) for s in run.stages]
        record = next(s for s in stages if s.name == name)
        if status == StageStatus.RUNNING:
            if not event.data.get("resumed"):
                record.runs += 1
                record.started_at, record.finished_at, record.version_id = _now(), None, None
            record.summary = ""
        else:
            record.summary = event.data.get("summary", "")
            record.version_id = event.data.get("version_id") or record.version_id
            if status != StageStatus.WAITING:
                record.finished_at = _now()
        record.status = status
        return await self._runs.update_run(run.id, stages=[s.model_dump(mode="json") for s in stages], current_stage=name)

    async def _fail_stage(self, run: WorkflowRun) -> WorkflowRun:
        stages = [s.model_copy(deep=True) for s in run.stages]
        for record in stages:
            if record.status == StageStatus.RUNNING:
                record.status, record.finished_at = StageStatus.FAILED, _now()
        return await self._runs.update_run(run.id, stages=[s.model_dump(mode="json") for s in stages])

    async def _end(self, run: WorkflowRun, status: WorkflowStatus, outcome: str, **changes) -> WorkflowRun:
        """The run is over: record it, cancel unanswered decisions, free the session."""
        for decision in await self._decisions.list_decisions(run.session_id, run.id, DecisionStatus.PENDING):
            await self._decisions.save_decision(decision.model_copy(update={"status": DecisionStatus.CANCELLED}))
        run = await self._runs.update_run(run.id, status=status, outcome=outcome, **changes)
        session_status = SessionStatus.FAILED if status == WorkflowStatus.FAILED else SessionStatus.COMPLETED
        await self._sessions.update(run.session_id, status=session_status, active_run_id=None)
        await self._chat.say(run.session_id, MessageRole.ASSISTANT, outcome, workflow_run_id=run.id,
                             version_id=run.final_version_id, error=status == WorkflowStatus.FAILED)
        return run


def _requests(data: dict) -> list[tuple[DecisionRequest, Optional[str]]]:
    answers: DecisionAnswers = data.get("answers") or {}
    return [(r := DecisionRequest.model_validate(raw), answers.get(r.key)) for raw in data.get("requests", [])]


def _check_answer(decision: Decision) -> None:
    if decision.answer is None:
        if not decision.allow_skip:
            raise InvalidDecisionAnswerError(decision.prompt, "an answer is required")
        return
    if decision.kind in ("choice", "approve") and decision.options \
            and decision.answer not in {o.id for o in decision.options}:
        raise InvalidDecisionAnswerError(decision.prompt, f"'{decision.answer}' is not one of the options")


def _run_data(run: WorkflowRun) -> dict:
    return {"run": run.model_dump(mode="json"), "final_version_id": run.final_version_id}
