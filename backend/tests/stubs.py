"""Test doubles shared across test packages (no network, no TeX)."""

from __future__ import annotations

import asyncio
from typing import Optional

from app.agent.assistant import ContentAssistant
from app.agent.instructions import (
    ContentOperation, InstructionInterpreter, InterpretedInstructions, RequestedChange,
)
from app.formatting import CompileResult, CompilerCapabilities, LatexCompiler
from app.formatting.compilation.log_parser import parse_latex_log


class StubLLMProvider:
    """Returns a fixed structured output — tests LLM-path logic without a network."""

    def __init__(self, output=None, error: Exception | None = None) -> None:
        self.output, self.error, self.calls = output, error, 0

    def get_chat_model(self):
        return self

    def with_structured_output(self, _schema):
        return self

    async def ainvoke(self, _messages):
        self.calls += 1
        if self.error:
            raise self.error
        return self.output


class FakeInterpreter(InstructionInterpreter):
    """Requests the given settings and content operations, e.g. FakeInterpreter(columns='2',
    edits=[('abstract', None, 'shorten')], ops=[ContentOperation(op='remove', part='section:1')])."""

    def __init__(self, out_of_scope: Optional[list[str]] = None,
                 edits: Optional[list[tuple[str, Optional[int], str]]] = None,
                 ops: Optional[list[ContentOperation]] = None, **changes: str) -> None:
        rewrites = [ContentOperation(op="rewrite", part=part, paragraph=paragraph, instruction=instruction)
                    for part, paragraph, instruction in edits or []]
        self.result = InterpretedInstructions(
            changes=[RequestedChange(setting=name, value=value, quote=f"{name}={value}") for name, value in changes.items()],
            content_ops=rewrites + list(ops or []),
            out_of_scope=out_of_scope or [],
        )
        self.calls = 0
        self.outlines: list = []

    async def interpret(self, instructions, requirements, outline):
        self.calls += 1
        self.outlines.append(outline)
        return self.result


class FakeAssistant(ContentAssistant):
    """'Condenses' by keeping the first `max_words` words; records every call."""

    def __init__(self) -> None:
        self.calls: list[int] = []
        self.rewrites: list[tuple[str, str, str]] = []
        self.writes: list[tuple[str, str, str]] = []
        self.references: list[tuple[str, list[str]]] = []

    async def condense(self, text: str, max_words: int) -> str:
        self.calls.append(max_words)
        return " ".join(text.split()[:max_words])

    async def rewrite(self, text: str, instruction: str, part: str, content_format: str) -> str:
        """'Rewrites' by upper-casing — visibly changed, nothing else touched; records what it was shown."""
        self.rewrites.append((part, text, instruction))
        return text.upper()

    async def write(self, what: str, instruction: str, paper: str, content_format: str) -> str:
        """'Writes' a recognisable sentence that cites [1]; records what was asked and the context it got."""
        self.writes.append((what, instruction, paper))
        return f"New text about {instruction} [1]."

    async def format_reference(self, details: str, examples: list[str]) -> str:
        self.references.append((details, examples))
        return f"Formatted: {details}"


def tiny_pdf(text: str = "paper") -> bytes:
    import fitz

    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    return document.tobytes()


class FakeCompiler(LatexCompiler):
    """Records sources; returns a real (tiny) PDF, or a LaTeX error when `fail=True`.
    With a `gate`, compiling waits until it is set (to hold a run mid-way)."""

    def __init__(self, fail: bool = False, crash: bool = False, gate: Optional[asyncio.Event] = None) -> None:
        self.fail, self.crash, self.gate = fail, crash, gate
        self.sources: list[str] = []
        self.engines: list[str] = []

    async def compile(self, source: str, engine: str) -> CompileResult:
        if self.gate is not None:
            await self.gate.wait()
        if self.crash:
            raise RuntimeError("compiler exploded")
        self.sources.append(source)
        self.engines.append(engine)
        if self.fail:
            log = "./paper.tex:3: Undefined control sequence."
            return CompileResult(success=False, log=log, diagnostics=parse_latex_log(log))
        log = "Output written on paper.pdf (1 page, 9 bytes)."
        return CompileResult(success=True, pdf=tiny_pdf(), log=log, diagnostics=parse_latex_log(log))

    async def capabilities(self, document_classes):
        if self.crash:
            return CompilerCapabilities(available=False, error="compiler exploded")
        return CompilerCapabilities(available=True, engines=["lualatex"], pandoc=False,
                                    classes={name: name != "sn-jnl" for name in document_classes})


class FakeConverter:
    """DOCX 'conversion' that records its input."""

    def __init__(self) -> None:
        self.sources: list[str] = []

    async def to_docx(self, latex_source: str) -> bytes:
        self.sources.append(latex_source)
        return b"PK fake docx"


class FakeGuidelineParser:
    """Finds the given rules in any text (`rules`: list of (setting, value, quote)); records what it read."""

    def __init__(self, rules=(), error: Exception | None = None) -> None:
        self.rules, self.error, self.read = list(rules), error, []

    async def extract(self, text: str):
        from app.requirements.models import ExtractedRule

        self.read.append(text)
        if self.error:
            raise self.error
        return [ExtractedRule(setting=s, value=v, quote=q) for s, v, q in self.rules if q in text]


# ── the LLM Council ───────────────────────────────────────────

class FakeReviewerModel:
    """A council model (reviewer or synthesizer) that answers by schema name, e.g.
    FakeReviewerModel("b", IndependentReview=council_review(...), CrossReview=RuntimeError("quota")).
    An answer may be a value, an exception (raised) or a function of the messages."""

    def __init__(self, name: str = "model", **answers) -> None:
        self.name, self.answers = name, answers
        self.calls: list[tuple[str, list]] = []  # (schema name, messages)

    def get_chat_model(self):
        return self

    def get_provider_name(self) -> str:
        return "Fake"

    def get_model_name(self) -> str:
        return self.name

    def describe(self) -> str:
        return f"Fake ({self.name})"

    def with_structured_output(self, schema, **_kwargs):
        return _BoundAnswer(self, schema.__name__)

    def asked(self, schema_name: str) -> list[list]:
        return [messages for name, messages in self.calls if name == schema_name]


class _BoundAnswer:
    def __init__(self, model: FakeReviewerModel, schema_name: str) -> None:
        self.model, self.schema_name = model, schema_name

    async def ainvoke(self, messages):
        self.model.calls.append((self.schema_name, messages))
        answer = self.model.answers.get(self.schema_name)
        if answer is None:
            raise RuntimeError(f"{self.model.name}: no {self.schema_name} answer scripted")
        if isinstance(answer, Exception):
            raise answer
        return answer(messages) if callable(answer) else answer


def council_review(scores=None, default: int = 4, issues=(), strengths=("Clear motivation",), confidence: int = 4):
    """An IndependentReview: `scores` overrides `default` per criterion id; issues as ReviewerIssue kwargs."""
    from app.review.models import CriterionScore, IndependentReview, ReviewerIssue
    from app.review.rubric import CRITERIA

    scores = {**{c: default for c in CRITERIA}, **(scores or {})}
    return IndependentReview(
        analysis="A short, readable paper.",
        scores=[CriterionScore(criterion=c, score=s, rationale=f"{c} looks like a {s}") for c, s in scores.items()],
        strengths=list(strengths), issues=[ReviewerIssue(**i) for i in issues], confidence=confidence,
    )


def council_cross(scores=None, verdicts=(), missed=()):
    """A CrossReview: final `scores` (criterion → score; others omitted = unchanged), issue verdicts as
    (issue id, 'confirm'/'reject') pairs, missed issues as ReviewerIssue kwargs."""
    from app.review.models import CrossReview, IssueVerdict, ReviewerIssue, ScoreRevision

    return CrossReview(
        scores=[ScoreRevision(criterion=c, score=s, stance="partly", comment="convinced by the others")
                for c, s in (scores or {}).items()],
        issue_verdicts=[IssueVerdict(issue_id=i, verdict=v, reason="checked") for i, v in verdicts],
        missed_issues=[ReviewerIssue(**i) for i in missed],
    )
