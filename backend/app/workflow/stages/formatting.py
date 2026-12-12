"""
formatting.py — [7] The Formatting Agent as a workflow stage
===============================================================
Runs the existing agent (render → compile → validate → remedies) on the
paper as it stands. Its questions (missing keywords, page limit, ...)
become workflow decisions; the answers resume the agent where it paused.
The result is a FORMATTED version and a formatting entry in its ledger.

The agent keeps its own LangGraph thread and checkpoints. It is driven in a
fresh context (`isolated`) so LangGraph does not treat it as a nested
subgraph of the workflow: its pause must reach this stage as questions,
not interrupt the workflow graph directly.
"""

from __future__ import annotations

import asyncio
import contextvars
import uuid
from typing import AsyncIterator, Awaitable, Callable, TypeVar

from app.agent import AgentEvent, FormattingAgent, Question
from app.agent.state import FormattingState, manuscript_of, report_of
from app.db.models import VersionKind
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.validation import CheckFamily, LedgerStatus, ValidationLedger, ValidationReport, ValidationResult
from app.versions import MEDIA_TYPES, PDF, REPORT, TEX, VersionFile, VersionStore
from app.workflow.impact import changed_parts
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState, approved_overrides

T = TypeVar("T")
_END = object()


async def isolated(awaitable_factory: Callable[[], Awaitable[T]]) -> T:
    """Await in a fresh context (no enclosing LangGraph run)."""
    return await asyncio.create_task(_call(awaitable_factory), context=contextvars.Context())


async def _call(factory: Callable[[], Awaitable[T]]) -> T:
    return await factory()


async def isolated_stream(stream_factory: Callable[[], AsyncIterator[AgentEvent]]) -> AsyncIterator[AgentEvent]:
    """Iterate an agent stream that runs in a fresh context; errors are re-raised here."""
    queue: asyncio.Queue = asyncio.Queue()

    async def pump() -> None:
        try:
            async for event in stream_factory():
                await queue.put(event)
        finally:
            await queue.put(_END)

    task = asyncio.create_task(pump(), context=contextvars.Context())
    try:
        while (item := await queue.get()) is not _END:
            yield item
        await task  # surfaces the agent's exception, if any
    finally:
        if not task.done():
            task.cancel()


def question_decision(question: Question, stage: str) -> DecisionRequest:
    return DecisionRequest(
        key=question.id, stage=stage, kind=question.kind, prompt=question.prompt, reason=question.reason,
        options=[DecisionOption(id=o.id, label=o.label) for o in question.options],
        recommended=question.recommended, placeholder=question.placeholder, allow_skip=question.allow_skip,
        context=question.context, autopilot=False,  # facts only the author knows
    )


def formatting_result(session_id: str, version_id: str, report: ValidationReport | None, evidence: str | None) -> ValidationResult:
    if report is None:
        return ValidationResult(session_id=session_id, version_id=version_id, check_family=CheckFamily.FORMATTING,
                                status=LedgerStatus.FAILED, summary="Not validated: the paper did not compile.")
    errors = [r for r in report.failures if r.severity == "error"]
    failed = sorted({r.check_id for r in errors})
    summary = f"{report.error_count} error(s), {report.warning_count} warning(s) against {report.journal_id}"
    if errors:  # name what is wrong, so the user can decide without opening the report
        summary += ": " + "; ".join(r.message + (f" (expected {r.expected}, found {r.actual})" if r.expected else "")
                                for r in errors[:3])
    return ValidationResult(
        session_id=session_id, version_id=version_id, check_family=CheckFamily.FORMATTING,
        status=LedgerStatus.PASSED if report.passed else LedgerStatus.FAILED,
        summary=summary + ".",
        details={"errors": report.error_count, "warnings": report.warning_count, "failed_checks": failed},
        evidence_ref=evidence,
    )


class FormattingStage(Stage):
    name, title = "formatting", "Formatting"

    def __init__(self, agent: FormattingAgent, versions: VersionStore, ledger: ValidationLedger) -> None:
        self._agent = agent
        self._versions = versions
        self._ledger = ledger

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        paused = state.get("formatting") or {}
        if paused.get("waiting"):
            thread = paused["thread"]
            stream = isolated_stream(lambda: self._agent.resume(thread, answers))
        else:
            thread = f"{ctx.run_id}:formatting:{uuid.uuid4().hex[:8]}"
            initial = await self._initial(state)
            stream = isolated_stream(lambda: self._agent.start(thread, initial))

        questions = None
        async for event in stream:
            if event.type == "questions":
                questions = [Question.model_validate(q) for q in event.data["questions"]]
            elif event.type in ("status", "warning"):
                ctx.emit(event.message, event.type)
        if questions:
            return StageOutcome.ask([question_decision(q, self.name) for q in questions],
                                    summary=f"The Formatting Agent needs {len(questions)} answer(s).",
                                    update={"formatting": {"thread": thread, "waiting": True}})
        return await self._store(thread, ctx)

    async def _initial(self, state: WorkflowState) -> FormattingState:
        base = await self._versions.get(state["current_version_id"])
        return {
            "session_id": state["session_id"], "base_version_id": base.id,
            "journal_id": state["journal_id"], "article_type": state["article_type"], "instructions": "",
            "overrides": approved_overrides(state),  # the requirements approved in the Requirements stage
            "manuscript": (await self._versions.read_manuscript(base)).model_dump(mode="json"),
            "base_formatted": False,
        }

    async def _store(self, thread: str, ctx: StageContext) -> StageOutcome:
        """The agent's result as a new FORMATTED version, validated, with its ledger entry."""
        result = await isolated(lambda: self._agent.state(thread))
        base = await self._versions.get(result["base_version_id"])
        manuscript, report = manuscript_of(result), report_of(result)
        files = [VersionFile(TEX, "paper.tex", result["latex_source"].encode("utf-8"), MEDIA_TYPES[TEX])]
        if result.get("pdf"):
            files.append(VersionFile(PDF, "paper.pdf", result["pdf"], MEDIA_TYPES[PDF]))
        version = await self._versions.create(
            ctx.session_id, VersionKind.FORMATTED, result["journal_id"], result["article_type"], manuscript,
            files=tuple(files), parent_id=base.id, summary=result.get("summary", ""), compiled=result.get("compiled"),
            report=report, created_by_stage=self.name,
            changed_sections=changed_parts(await self._versions.read_manuscript(base), manuscript),
        )
        evidence = version.artifacts[REPORT].key if REPORT in version.artifacts else None
        entry = await self._ledger.add_result(formatting_result(ctx.session_id, version.id, report, evidence))
        return StageOutcome(
            summary=f"V{version.number} formatted for {result['journal_id']}: {entry.summary}",
            version_id=version.id, update={"current_version_id": version.id, "formatting": {}},
        )
