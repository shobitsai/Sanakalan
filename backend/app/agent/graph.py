"""
graph.py — The Formatting Agent (LangGraph)
==============================================

    START → interpret → edit_content ─(conflicts)→ ask → apply_answers ─┐
                              │   └─(nothing to do)──────────────────────┼──▶ finalize
                              └─────────────────────────────────────────▶ build → validate → plan_remedies
                                                          ▲                   │      │
                                   apply_answers ← ask ←──┼───(fixable)───────┘      │
                                                                     (done / max rounds)
                                                                                     ▼
                                                                         finalize → END

* The agent REASONS (what conflicts, what to ask, what an answer means);
  tools EXECUTE (renderer, compiler, validator) — architecture §1.
* `edit_content` carries out the content operations the user asked for —
  rewrite / add / remove one part each (content_ops.py), every one checked
  to have changed nothing else.
* `ask` pauses the run with LangGraph's interrupt(); the checkpointer keeps
  the state until the user answers (even across restarts with PostgreSQL).
* Persistence of versions/messages is NOT done here — see
  services/runs.py — so this graph can be embedded as a
  subgraph of the full Sankalan workflow (`builder()`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, AsyncIterator, Optional, Union

from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from app.agent.assistant import ContentAssistant
from app.agent.content_parts import outline
from app.agent.content_ops import ContentEditor, ContentOpError, order_operations
from app.agent.events import AgentEvent
from app.agent.instructions import SETTINGS, ContentOperation, InstructionInterpreter
from app.agent.questions import Answers, Question, QuestionOption, answered
from app.agent.remedies import REMEDIES, RemedyContext
from app.agent.state import FormattingState, diagnostics_of, manuscript_of, pending_of, report_of
from app.agent.summary import summarize, summarize_unchanged
from app.formatting import CompileResult, DocumentRenderer, LatexCompiler
from app.journals import JournalCatalog, JournalRequirements
from app.journals.merge import deep_merge
from app.requirements.conflicts import check_request
from app.validation import FormattingValidator, ValidationSubject

SETTING_PREFIX = "setting:"
FOLLOW_JOURNAL, FOLLOW_REQUEST = "journal", "request"


@dataclass
class AgentDependencies:
    journals: JournalCatalog
    renderer: DocumentRenderer
    compiler: LatexCompiler
    validator: FormattingValidator
    interpreter: InstructionInterpreter
    assistant: ContentAssistant
    max_fix_rounds: int
    max_content_edits: int
    content_context_chars: int = 30000


_OP_STATUS = {
    "rewrite": "Rewriting the part you named", "add_section": "Writing the new section",
    "add_paragraph": "Writing the new paragraph", "add_reference": "Formatting the new reference",
    "remove": "Removing what you asked",
}


def _emit(type_: str, message: str, **data: Any) -> None:
    get_stream_writer()({"type": type_, "message": message, "data": data})


class FormattingAgent:
    def __init__(self, deps: AgentDependencies, checkpointer: Any) -> None:
        self._deps = deps
        self._editor = ContentEditor(deps.assistant, deps.content_context_chars)
        self._graph = self.builder().compile(checkpointer=checkpointer)

    # ── graph definition ──────────────────────────────────────

    def builder(self) -> StateGraph:
        graph = StateGraph(FormattingState)
        graph.add_node("interpret", self._interpret)
        graph.add_node("edit_content", self._edit_content)
        graph.add_node("ask", self._ask)
        graph.add_node("apply_answers", self._apply_answers)
        graph.add_node("build", self._build)
        graph.add_node("validate", self._validate)
        graph.add_node("plan_remedies", self._plan_remedies)
        graph.add_node("finalize", self._finalize)

        graph.add_edge(START, "interpret")
        graph.add_edge("interpret", "edit_content")
        graph.add_conditional_edges("edit_content", self._after_edits,
                                    {"ask": "ask", "build": "build", "skip": "finalize"})
        graph.add_edge("ask", "apply_answers")
        graph.add_edge("apply_answers", "build")
        graph.add_edge("build", "validate")
        graph.add_edge("validate", "plan_remedies")
        graph.add_conditional_edges("plan_remedies", self._has_questions, {True: "ask", False: "finalize"})
        graph.add_edge("finalize", END)
        return graph

    # ── public API ────────────────────────────────────────────

    async def start(self, run_id: str, initial: FormattingState) -> AsyncIterator[AgentEvent]:
        async for event in self._stream(initial, run_id):
            yield event

    async def resume(self, run_id: str, answers: Answers) -> AsyncIterator[AgentEvent]:
        async for event in self._stream(Command(resume=answers), run_id):
            yield event

    async def state(self, run_id: str) -> FormattingState:
        return (await self._graph.aget_state(self._config(run_id))).values

    async def pending_questions(self, run_id: str) -> list[Question]:
        snapshot = await self._graph.aget_state(self._config(run_id))
        if not snapshot.interrupts:
            return []
        return [Question.model_validate(q) for q in snapshot.interrupts[0].value["questions"]]

    # ── nodes ─────────────────────────────────────────────────

    def _requirements(self, state: FormattingState) -> JournalRequirements:
        return self._deps.journals.resolve(state["journal_id"], state["article_type"], state.get("overrides") or None)

    async def _interpret(self, state: FormattingState) -> dict:
        requirements = self._requirements(state)
        update: dict[str, Any] = {
            # normalise to the resolved journal / article type (e.g. the journal's default type)
            "journal_id": requirements.profile_id, "article_type": requirements.article_type,
            "overrides": state.get("overrides", {}), "asked": [], "notes": [],
            "rounds": 0, "pending": [], "answers": {}, "edit_requests": [], "edits": [], "unchanged": False,
        }
        instructions = state.get("instructions", "").strip()
        if not instructions:
            return update
        _emit("status", "Reading your instructions...")
        manuscript = manuscript_of(state)
        interpreted = await self._deps.interpreter.interpret(instructions, requirements, outline(manuscript))
        questions, notes = [], []
        overrides = dict(update["overrides"])
        for change in interpreted.changes:
            check = check_request(change.setting, change.value, requirements)  # shared with the Requirements stage
            setting, value, current = check.setting, check.value, check.current
            if check.outcome == "invalid":
                notes.append(f"Ignored “{change.quote or change.value}”: {check.error}.")
                continue
            if check.outcome == "same":
                notes.append(f"The {setting.label} is already {setting.describe(current)}.")
                continue
            if check.outcome == "adds":  # the journal sets nothing here: nothing to choose between
                overrides = deep_merge(overrides, setting.override(value))
                notes.append(f"Using {setting.label} = {setting.describe(value)} (the journal sets none).")
                continue
            questions.append(Question(
                id=f"{SETTING_PREFIX}{change.setting}", kind="choice",
                prompt=(f"{requirements.name} specifies {setting.label} = {setting.describe(current)}, "
                        f"but you asked for {setting.describe(value)}. Which should I use?"),
                reason=change.quote,
                options=[QuestionOption(id=FOLLOW_JOURNAL, label=f"Follow the journal ({setting.describe(current)})"),
                         QuestionOption(id=FOLLOW_REQUEST, label=f"Use {setting.describe(value)} anyway")],
                recommended=FOLLOW_JOURNAL,
                context={"setting": change.setting, "value": json.dumps(value)},
            ).model_dump())
        ops = interpreted.content_ops[: self._deps.max_content_edits]
        if len(interpreted.content_ops) > len(ops):
            notes.append(f"I make at most {len(ops)} content changes per message — send the rest separately.")
        notes += [f"I can't do this here: {item}." for item in interpreted.out_of_scope]
        return {**update, "overrides": overrides, "pending": questions, "notes": notes,
                "edit_requests": [op.model_dump() for op in ops]}

    async def _edit_content(self, state: FormattingState) -> dict:
        """Carry out the content operations — each changes ONE thing and is verified to change nothing else."""
        manuscript, notes, edits = manuscript_of(state), list(state.get("notes", [])), list(state.get("edits", []))
        ops = order_operations([ContentOperation.model_validate(op) for op in state.get("edit_requests", [])])
        for op in ops:
            _emit("status", f"{_OP_STATUS[op.op]}...")
            try:
                manuscript, edit = await self._editor.apply(manuscript, op)
            except ContentOpError as exc:
                notes.append(f"Couldn't {op.op.replace('_', ' ')} for “{op.quote or op.instruction or op.part}”: {exc}.")
                continue
            edits.append(edit.as_dict())
            notes.append(edit.note)
        # a message that asked for nothing doable must not produce an identical new version
        unchanged = (bool(state.get("instructions", "").strip()) and state.get("base_formatted", False)
                     and not edits and not state.get("pending"))
        return {"manuscript": manuscript.model_dump(mode="json"), "notes": notes, "edits": edits,
                "edit_requests": [], "unchanged": unchanged}

    async def _ask(self, state: FormattingState) -> dict:
        questions = pending_of(state)
        answers = interrupt({"questions": [q.model_dump() for q in questions]})
        return {"answers": answers or {}, "asked": [*state.get("asked", []), *(q.id for q in questions)]}

    async def _apply_answers(self, state: FormattingState) -> dict:
        requirements = self._requirements(state)
        ctx = RemedyContext(manuscript_of(state), requirements, self._deps.assistant)
        overrides, notes = dict(state.get("overrides", {})), list(state.get("notes", []))
        answers, fix_round = state.get("answers", {}), False
        for question in pending_of(state):
            answer = answered(answers, question)
            if question.id.startswith(SETTING_PREFIX):
                setting = SETTINGS[question.context["setting"]]
                if answer == FOLLOW_REQUEST:
                    value = json.loads(question.context["value"])
                    overrides = deep_merge(overrides, setting.override(value))
                    notes.append(f"Using {setting.label} = {setting.describe(value)} as you asked (overrides the journal).")
                else:
                    notes.append(f"Kept the journal's {setting.label}.")
                continue
            fix_round = True
            if answer is None:
                notes.append(f"Skipped: {question.prompt}")
                continue
            _emit("status", f"Applying your answer: {question.prompt[:60]}")
            ctx.manuscript, note = await REMEDIES[question.id.split(":")[0]].apply(question, answer, ctx)
            notes.append(note)
        return {
            "manuscript": ctx.manuscript.model_dump(mode="json"),
            "overrides": overrides,
            "notes": notes,
            "pending": [],
            "answers": {},
            "rounds": state.get("rounds", 0) + (1 if fix_round else 0),
        }

    async def _build(self, state: FormattingState) -> dict:
        requirements = self._requirements(state)
        _emit("status", f"Rendering for {requirements.name} ({requirements.article_type_label})...")
        rendered = self._deps.renderer.render(manuscript_of(state), requirements)
        _emit("status", f"Compiling with {rendered.engine}...")
        result = await self._deps.compiler.compile(rendered.source, rendered.engine)
        if not result.success:
            _emit("warning", f"Compilation failed: {result.summary}")
        return {
            "latex_source": rendered.source,
            "engine": rendered.engine,
            "pdf": result.pdf,
            "compiled": result.success,
            "diagnostics": result.diagnostics.model_dump(mode="json"),
        }

    async def _validate(self, state: FormattingState) -> dict:
        requirements = self._requirements(state)
        build = CompileResult(success=state["compiled"], pdf=state.get("pdf"), diagnostics=diagnostics_of(state))
        report = self._deps.validator.validate(
            ValidationSubject(manuscript_of(state), requirements, state["latex_source"], build)
        )
        _emit("status", f"Validation {'passed' if report.passed else 'found issues'}: "
                        f"{report.error_count} error(s), {report.warning_count} warning(s).",
              error_count=report.error_count, warning_count=report.warning_count)
        return {"report": report.model_dump(mode="json")}

    async def _plan_remedies(self, state: FormattingState) -> dict:
        report = report_of(state)
        if report.passed or state.get("rounds", 0) >= self._deps.max_fix_rounds:
            return {"pending": []}
        ctx = RemedyContext(manuscript_of(state), self._requirements(state), self._deps.assistant)
        by_check: dict[str, list] = {}
        for failure in report.failures:
            if failure.severity == "error" and failure.check_id in REMEDIES:
                by_check.setdefault(failure.check_id, []).append(failure)
        asked = set(state.get("asked", []))
        questions = [
            q for check_id, failures in by_check.items()
            for q in REMEDIES[check_id].questions(failures, ctx) if q.id not in asked
        ]
        if questions:
            _emit("status", f"I need {len(questions)} answer(s) from you to meet the journal's requirements.")
        return {"pending": [q.model_dump() for q in questions]}

    async def _finalize(self, state: FormattingState) -> dict:
        if state.get("unchanged"):
            _emit("status", "Nothing to change.")
            return {"summary": summarize_unchanged(state.get("notes", []))}
        summary = summarize(self._requirements(state), report_of(state), state.get("notes", []))
        _emit("status", "Formatting run finished.")
        return {"summary": summary}

    @staticmethod
    def _has_questions(state: FormattingState) -> bool:
        return bool(state.get("pending"))

    @staticmethod
    def _after_edits(state: FormattingState) -> str:
        if state.get("pending"):
            return "ask"
        return "skip" if state.get("unchanged") else "build"

    # ── streaming ─────────────────────────────────────────────

    @staticmethod
    def _config(run_id: str) -> dict:
        return {"configurable": {"thread_id": run_id}}

    async def _stream(self, graph_input: Union[FormattingState, Command], run_id: str) -> AsyncIterator[AgentEvent]:
        config = self._config(run_id)
        questions: Optional[list[dict]] = None
        async for mode, chunk in self._graph.astream(graph_input, config, stream_mode=["custom", "updates"]):
            if mode == "custom":
                yield AgentEvent.model_validate(chunk)
            elif "__interrupt__" in chunk:
                # announced only once the stream ends: by then the paused run is saved, so
                # pending_questions() — what clients fetch on this event — already returns them
                questions = chunk["__interrupt__"][0].value["questions"]
        if questions is not None:
            yield AgentEvent(type="questions", message=f"{len(questions)} question(s) for you.",
                             data={"questions": questions})
            return
        snapshot = await self._graph.aget_state(config)
        if not snapshot.next:
            yield AgentEvent(type="done", message=snapshot.values.get("summary", ""))
