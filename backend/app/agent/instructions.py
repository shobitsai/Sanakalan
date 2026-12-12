"""
instructions.py — Turning the user's free-text instructions into actions
==========================================================================
The LLM maps a message to two kinds of typed, validated actions:

* rule settings — the allow-list shared with journal guidelines
  (app/requirements/settings.py: columns, font size, page limit, ...);
* content operations, each aimed at one place in the paper's outline:
  rewrite a part (title, abstract, a section, a paragraph, a reference),
  add a section / paragraph / reference, or remove one.

It sees only the outline (names and sizes), never the text; content_ops.py
carries the operations out one by one. Anything else is reported as out of
scope.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Literal, Optional

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.agent.content_parts import PartInfo
from app.journals.models import JournalRequirements
from app.llm import AbstractLLMProvider
from app.requirements.settings import SETTINGS, SettingName


class RequestedChange(BaseModel):
    setting: SettingName
    value: str = Field(description="Requested value, e.g. '1', '11', 'a4', 'true', '12'")
    quote: str = Field(default="", description="The part of the instruction that asked for it")


ContentOp = Literal["rewrite", "add_section", "add_paragraph", "add_reference", "remove"]


class ContentOperation(BaseModel):
    op: ContentOp = Field(description="rewrite | add_section | add_paragraph | add_reference | remove")
    part: str = Field(default="", description=(
        "Outline id. rewrite/remove: the part to change ('abstract', 'section:2', 'reference:3'); "
        "add_section: the part the new section goes before/after; add_paragraph: the section; add_reference: ''"))
    paragraph: Optional[int] = Field(default=None, description=(
        "1-based. rewrite/remove: one paragraph of the section; add_paragraph: insert after this paragraph "
        "(0 = at the start, null = at the end)"))
    position: Literal["before", "after"] = Field(default="after", description="add_section: relative to `part`")
    heading: str = Field(default="", description="add_section: the new section's heading, e.g. 'Limitations'")
    instruction: str = Field(default="", description=(
        "rewrite: what to change; add_section/add_paragraph: what to write about; "
        "add_reference: the reference details exactly as the user gave them"))
    quote: str = Field(default="", description="The part of the message that asked for it")


class InterpretedInstructions(BaseModel):
    changes: list[RequestedChange] = Field(default_factory=list)
    content_ops: list[ContentOperation] = Field(default_factory=list)
    out_of_scope: list[str] = Field(default_factory=list, description="Requests none of the above can do")


class InstructionInterpreter(ABC):
    @abstractmethod
    async def interpret(
        self, instructions: str, requirements: JournalRequirements, outline: list[PartInfo]
    ) -> InterpretedInstructions:
        """Map free text to allowed setting changes and content operations on outline parts."""


_SYSTEM = """You turn a researcher's message about their paper into structured actions.

1. Rule settings — allowed names: {settings}.
   Only when explicitly asked. Values must be plain: numbers ('1', '11', '1.5', '12'), 'a4'/'letter', 'true'/'false',
   'numeric'/'author-year', or 'no limit'.

2. Content operations on the paper. Its parts (id: name, size; indentation = subsection):
{outline}
   - rewrite: change the wording of an existing part — shorten, expand, rephrase, fix grammar, change tone,
     correct a reference entry ('reference:<n>'). Set `paragraph` when the user names one paragraph.
   - add_section: a NEW section. `heading` = its title; `part` + `position` = where (e.g. after 'section:4');
     no place given → part '' (it goes at the end of the body). `instruction` = what it should cover.
   - add_paragraph: a NEW paragraph in section `part`, after paragraph `paragraph` (0 = start, null = end).
   - add_reference: a NEW bibliography entry. Put the details the user gave in `instruction`. If the user gave
     no details (no authors/title/venue), do NOT invent any: put it in `out_of_scope` asking for the details.
   - remove: delete a section (with its subsections), one paragraph, or one reference.
   Use exact outline ids. One entry per change; never touch parts the user did not ask about. "Everywhere" /
   "the whole paper" = one rewrite per relevant part. To cite a newly added reference, add a rewrite of the
   paragraph that should cite it.
   Never rewrite a part with 0 words. Return AT MOST {max_ops} content operations: if the request needs more
   (e.g. "shorten the whole paper"), keep the {max_ops} largest relevant parts and add ONE `out_of_scope` line
   saying the rest must be requested in follow-up messages.

3. Everything else (e.g. writing a whole new paper, changing citation style settings) goes into
   `out_of_scope`, phrased briefly.
If nothing applies, return empty lists."""


def _outline_lines(outline: list[PartInfo]) -> str:
    lines = []
    for p in outline:
        size = f"{p.words} {'keywords' if p.id == 'keywords' else 'words'}"
        if p.paragraphs > 1:
            size += f", {p.paragraphs} paragraphs"
        lines.append(f"   - {p.id}: {p.label} ({size})")
    return "\n".join(lines)


_TOO_LONG = ("that request needs more changes than I can plan in one go — ask for it a few sections at a time "
             "(e.g. 'shorten the Introduction and Related Work')")


def _is_malformed_output(exc: Exception) -> bool:
    """The model's structured answer was cut off or not valid JSON (e.g. Groq 'tool_use_failed')."""
    text = str(exc)
    return "tool_use_failed" in text or "Failed to parse tool call" in text or type(exc).__name__ in {
        "OutputParserException", "ValidationError"}


class LLMInstructionInterpreter(InstructionInterpreter):
    def __init__(self, llm_provider: AbstractLLMProvider, max_chars: int, max_ops: int = 8) -> None:
        self._llm = llm_provider.get_chat_model().with_structured_output(InterpretedInstructions)
        self._max_chars = max_chars
        self._max_ops = max_ops

    async def interpret(
        self, instructions: str, requirements: JournalRequirements, outline: list[PartInfo]
    ) -> InterpretedInstructions:
        settings = ", ".join(f"{name} ({s.label}, currently {s.describe(s.current(requirements))})"
                             for name, s in SETTINGS.items())
        system = _SYSTEM.format(settings=settings, outline=_outline_lines(outline), max_ops=self._max_ops)
        try:
            return await self._llm.ainvoke([SystemMessage(content=system),
                                            HumanMessage(content=instructions[: self._max_chars])])
        except Exception as exc:
            if not _is_malformed_output(exc):
                raise
            return InterpretedInstructions(out_of_scope=[_TOO_LONG])
