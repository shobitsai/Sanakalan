"""
graph.py — The workflow as a deterministic LangGraph graph
=============================================================

    START → intake → requirements → plan → baseline → revision → humanisation
          → formatting → final_validation → approval → END
                 ▲            │  (any stage that asks)        │
                 └── decide ◀─┘                               └─(fails, rounds left)→ revision

* The orchestrator is code, not an LLM (architecture §9): stages run in
  registry order; a stage may route elsewhere (`goto`) or stop the run.
* A stage that needs the user returns decisions → `decide` pauses the run
  with interrupt(); the checkpointer keeps it (across restarts with
  PostgreSQL) until the answers arrive, then the same stage runs again.
* Autopilot answers decisions marked `autopilot` with their recommended
  option inside the stage's node — no pause. When a stage asks routine and
  real decisions together, only the real ones are asked; the stage then
  gets both sets of answers at once.
* Nothing is persisted here: progress is streamed as WorkflowEvents and
  recorded by the workflow service.
"""

from __future__ import annotations

from typing import Any, AsyncIterator, Optional, Union

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.decisions import DecisionAnswers
from app.workflow.models import StageRecord, StageStatus, WorkflowEvent
from app.workflow.stages.base import Stage, StageContext
from app.workflow.state import STOP, WorkflowState, options_of

DECIDE = "decide"


class WorkflowGraph:
    def __init__(self, stages: list[Stage], checkpointer: Any) -> None:
        names = [stage.name for stage in stages]
        if len(set(names)) != len(names) or DECIDE in names:
            raise ValueError(f"Stage names must be unique and not '{DECIDE}': {names}")
        self._stages = stages
        self._graph = self.builder().compile(checkpointer=checkpointer)

    def stage_records(self) -> list[StageRecord]:
        """The registered pipeline, as fresh (pending) stage records."""
        return [stage.record() for stage in self._stages]

    # ── graph definition ──────────────────────────────────────

    def builder(self) -> StateGraph:
        graph = StateGraph(WorkflowState)
        names = [stage.name for stage in self._stages]
        targets = {**{name: name for name in names}, DECIDE: DECIDE, END: END}
        for index, stage in enumerate(self._stages):
            graph.add_node(stage.name, self._node(stage))
            graph.add_conditional_edges(stage.name, self._router(names[index + 1] if index + 1 < len(names) else END),
                                        targets)
        graph.add_node(DECIDE, self._decide)
        graph.add_conditional_edges(DECIDE, lambda state: state["return_to"], {name: name for name in names})
        graph.add_edge(START, names[0])
        return graph

    @staticmethod
    def _router(following: str):
        def route(state: WorkflowState) -> str:
            if state.get("asking"):
                return DECIDE
            goto = state.get("goto")
            if goto == STOP:
                return END
            return goto or following
        return route

    def _node(self, stage: Stage):
        async def node(state: WorkflowState) -> dict:
            write = get_stream_writer()
            options = options_of(state)
            ctx = StageContext(
                run_id=state["run_id"], session_id=state["session_id"], options=options,
                stages=self.stage_records(),
                emit=lambda message, type_="status": write({"type": type_, "message": message, "data": {}}),
            )
            answers: DecisionAnswers = {}
            if state.get("return_to") == stage.name:  # resumed: the user's answers + what autopilot answered before
                answers = {**(state.get("preanswered") or {}), **(state.get("answers") or {})}
            write(_stage_event(stage, StageStatus.RUNNING, "", resumed=bool(answers)))

            update: dict[str, Any] = {}
            outcome = await stage.run(state, answers, ctx)
            auto: DecisionAnswers = {}
            while outcome.decisions and options.autopilot:
                routine = [d for d in outcome.decisions if d.autopilot and d.recommended]
                if not routine:
                    break
                auto = {d.key: d.recommended for d in routine}
                write({"type": "autopilot", "message": f"Autopilot answered {len(auto)} decision(s) in {stage.title}.",
                       "data": {"stage": stage.name, "requests": [d.model_dump(mode="json") for d in routine],
                                "answers": auto}})
                update.update(outcome.update)
                if len(routine) < len(outcome.decisions):  # the rest needs the user; the stage gets all answers at once
                    break
                outcome = await stage.run({**state, **update}, auto, ctx)
                auto = {}
            update.update(outcome.update)

            asking = [d for d in outcome.decisions if d.key not in auto]
            if asking:
                summary = (f"{len(asking)} decision(s) for you; autopilot answered {len(auto)}." if auto
                           else outcome.summary)
                write(_stage_event(stage, StageStatus.WAITING, summary))
                return {**update, "asking": [d.model_dump(mode="json") for d in asking], "preanswered": auto,
                        "return_to": stage.name, "answers": {}, "goto": None}
            write(_stage_event(stage, outcome.status, outcome.summary, version_id=outcome.version_id))
            return {**update, "asking": [], "preanswered": {}, "return_to": None, "answers": {}, "goto": outcome.goto}
        return node

    @staticmethod
    async def _decide(state: WorkflowState) -> dict:
        answers = interrupt({"stage": state["return_to"], "requests": state["asking"]})
        return {"answers": answers or {}, "asking": []}

    # ── public API ────────────────────────────────────────────

    async def start(self, run_id: str, initial: WorkflowState) -> AsyncIterator[WorkflowEvent]:
        async for event in self._stream(initial, run_id):
            yield event

    async def resume(self, run_id: str, answers: DecisionAnswers) -> AsyncIterator[WorkflowEvent]:
        """Continue a paused run with the user's answers (decision key → answer)."""
        async for event in self._stream(Command(resume=answers), run_id):
            yield event

    async def proceed(self, run_id: str) -> AsyncIterator[WorkflowEvent]:
        """Continue a run from its last checkpoint (after a restart)."""
        async for event in self._stream(None, run_id):
            yield event

    async def has_checkpoint(self, run_id: str) -> bool:
        return bool((await self._graph.aget_state(self._config(run_id))).values)

    async def state(self, run_id: str) -> WorkflowState:
        return (await self._graph.aget_state(self._config(run_id))).values

    # ── streaming ─────────────────────────────────────────────

    @staticmethod
    def _config(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}}

    async def _stream(self, graph_input: Union[WorkflowState, Command, None], run_id: str) -> AsyncIterator[WorkflowEvent]:
        config = self._config(run_id)
        asked: Optional[dict] = None
        async for mode, chunk in self._graph.astream(graph_input, config, stream_mode=["custom", "updates"]):
            if mode == "custom":
                yield WorkflowEvent.model_validate(chunk)
            elif "__interrupt__" in chunk:
                asked = chunk["__interrupt__"][0].value
        if asked is not None:
            # announced once the stream ends: by then the paused run is saved
            yield WorkflowEvent(type="decisions", message=f"{len(asked['requests'])} decision(s) for you.", data=asked)
            return
        snapshot = await self._graph.aget_state(config)
        if not snapshot.next:
            values = snapshot.values
            yield WorkflowEvent(type="done", message=values.get("outcome", ""),
                                data={"final_version_id": values.get("final_version_id")})


def _stage_event(stage: Stage, status: StageStatus, summary: str, **data: Any) -> dict:
    message = f"{stage.title}: {summary}" if summary else f"{stage.title}..."
    return {"type": "stage", "message": message,
            "data": {"stage": stage.name, "status": status.value, "summary": summary, **data}}
