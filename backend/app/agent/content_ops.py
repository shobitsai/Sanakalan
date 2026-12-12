"""
content_ops.py — Carrying out the content operations a user asked for
=======================================================================
    rewrite        change the wording of one part (title … one paragraph … one reference)
    add_section    write a NEW section and insert it before/after a section
    add_paragraph  write a NEW paragraph and insert it into a section
    add_reference  format a NEW bibliography entry from the user's details
    remove         delete a section (with subsections), a paragraph or an uncited reference

The LLM only ever produces the text of the ONE thing being written; the
change itself is made by content_parts.py, and every operation is checked
to have changed nothing else. Generated text may only cite existing
references, may not invent facts ([TODO: …] placeholders instead), and
anything suspicious is returned as a warning for the user to review.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Optional

from app.agent import content_parts as parts
from app.agent.assistant import ContentAssistant
from app.agent.content_parts import PartNotFoundError, PartRef
from app.agent.instructions import ContentOperation
from app.documents import Manuscript
from app.llm.text import unwrap_content_blocks

_TODO = re.compile(r"\[TODO[^\]]*\]", re.IGNORECASE)


class ContentOpError(ValueError):
    """An operation that cannot be carried out; the message is shown to the user."""


@dataclass
class AppliedEdit:
    """One change made to the paper — shown to the user as a before/after diff."""

    title: str  # e.g. 'Added a new section “Limitations” after the “Discussion” section'
    part: str  # the part as it is called now, e.g. 'paragraph 3 of the “Introduction” section'
    instruction: str
    before: str
    after: str
    warnings: list[str] = field(default_factory=list)

    @property
    def note(self) -> str:
        words = (f"{len(self.before.split())} → {len(self.after.split())} words" if self.before and self.after
                 else f"{len((self.after or self.before).split())} words")
        asked = f" ({self.instruction})" if self.instruction else ""
        return " ".join([f"{self.title}{asked}: {words}.", *(f"⚠ {w}" for w in self.warnings)])

    def as_dict(self) -> dict:
        return asdict(self)


def paper_context(m: Manuscript, max_chars: int) -> str:
    """The paper as read-only context for writing new text (truncated to `max_chars`)."""
    blocks = [f"Title: {m.title}"]
    if m.abstract:
        blocks.append(f"Abstract: {m.abstract}")
    if m.keywords:
        blocks.append(f"Keywords: {', '.join(m.keywords)}")
    blocks += [f"{'#' * s.level} {s.heading}\n{s.content}" for s in m.sections]
    if m.references:
        blocks.append("References:\n" + "\n".join(f"[{n}] {entry}" for n, entry in enumerate(m.references, start=1)))
    text = "\n\n".join(blocks)
    return text if len(text) <= max_chars else text[:max_chars] + "\n…[truncated]"


def _number(op: ContentOperation, kind: str) -> Optional[int]:
    """The n of 'section:n' / 'reference:n' when `op.part` is of that kind."""
    prefix, _, value = op.part.partition(":")
    return int(value) if prefix == kind and value.isdigit() else None


def _rank_within_section(op: ContentOperation) -> int:
    if op.op == "add_section":
        return 0 if op.position == "after" else 4  # after: shifts nothing earlier; before: shifts this section
    if op.paragraph is not None:
        return 1  # paragraph-level ops, highest paragraph first
    return 3 if op.op == "remove" else 2


def order_operations(ops: list[ContentOperation]) -> list[ContentOperation]:
    """An order in which no operation shifts the address of one still to come."""
    def key(op: ContentOperation) -> tuple:
        if op.op == "add_reference":
            return (0,)  # first: appending shifts nothing, and later rewrites may cite the new entry
        if op.part.startswith("reference:"):
            return (5, -(_number(op, "reference") or 0)) if op.op == "remove" else (1,)  # removals renumber: last
        section = _number(op, "section")
        if section is None:
            if op.op == "add_section":  # at the end of the body shifts nothing; at the start shifts all
                return (2,) if op.part in ("", "references") else (6,)
            return (4,)  # title / abstract / keywords
        paragraph = op.paragraph if op.paragraph is not None else 10**6  # "at the end" = after every paragraph
        return (3, -section, _rank_within_section(op), -paragraph)  # sections bottom-up
    return sorted(ops, key=key)


class ContentEditor:
    def __init__(self, assistant: ContentAssistant, context_chars: int) -> None:
        self._assistant = assistant
        self._context_chars = context_chars

    async def apply(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        handler = {
            "rewrite": self._rewrite, "add_section": self._add_section, "add_paragraph": self._add_paragraph,
            "add_reference": self._add_reference, "remove": self._remove,
        }[op.op]
        try:
            return await handler(m, op)
        except PartNotFoundError as exc:
            raise ContentOpError(str(exc)) from exc

    # ── operations ────────────────────────────────────────────

    async def _rewrite(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        ref = PartRef(part=op.part, paragraph=op.paragraph)
        name = parts.label(m, ref)
        before = parts.read_part(m, ref)
        # a model reply that leaked in as a raw list of blocks is unwrapped first (else it is kept "as written")
        after = await self._assistant.rewrite(unwrap_content_blocks(before), op.instruction, name, m.content_format)
        if not after.strip() or after.strip() == before.strip():
            raise ContentOpError(f"“{op.instruction}” produced no change to {name}")
        edited = parts.replace_part(m, ref, after)
        parts.assert_only_changed(m, edited, ref)
        after = parts.read_part(edited, ref)
        warnings = [] if ref.part.startswith("reference:") else self._citation_warnings(edited, before, after)
        return edited, AppliedEdit(f"Edited {name}", name, op.instruction, before, after, warnings)

    async def _add_section(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        heading = " ".join(op.heading.split()) or "New section"
        anchor = PartRef(part=op.part) if op.part and op.part != "references" else None
        level = 1
        if anchor is not None and anchor.part.startswith("section:"):
            index = parts.section_index(m, anchor)
            level, where = m.sections[index].level, f"{op.position} {parts.section_label(m, index)}"
        elif anchor is not None:
            parts.read_part(m, anchor)  # validates title / abstract / keywords
            where = "at the start of the body"
        else:
            where = "at the end of the body"
        at = parts.section_insert_index(m, anchor, op.position)
        text = await self._write(m, f"a new section titled “{heading}”, placed {where}", op.instruction)
        edited = parts.insert_section(m, at, heading, text, level)
        parts.assert_only_section_inserted(m, edited, at)
        after = edited.sections[at].content
        return edited, AppliedEdit(f"Added a new section “{heading}” {where}", parts.section_label(edited, at),
                                   op.instruction, "", after, self._new_text_warnings(edited, after))

    async def _add_paragraph(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        index = parts.section_index(m, PartRef(part=op.part))
        section = parts.section_label(m, index)
        where = (f"at the start of {section}" if op.paragraph == 0 else
                 f"at the end of {section}" if op.paragraph is None else f"after paragraph {op.paragraph} of {section}")
        text = await self._write(m, f"one new paragraph, placed {where}", op.instruction)
        edited, number = parts.insert_paragraph(m, index, op.paragraph, text)
        parts.assert_only_paragraph_inserted(m, edited, index, number)
        after = parts.read_part(edited, PartRef(part=op.part, paragraph=number))
        return edited, AppliedEdit(f"Added a paragraph {where}", f"paragraph {number} of {section}",
                                   op.instruction, "", after, self._new_text_warnings(edited, after))

    async def _add_reference(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        details = op.instruction.strip()
        if not details:
            raise ContentOpError("tell me the reference's details (authors, title, venue, year) to add it")
        examples = [parts.reference_body(r) for r in m.references[:3]]
        text = await self._assistant.format_reference(details, examples)
        if not text.strip():
            raise ContentOpError("the reference could not be formatted from those details")
        edited, number = parts.add_reference(m, text)
        parts.assert_only_reference_added(m, edited)
        after = parts.reference_body(edited.references[-1])
        return edited, AppliedEdit(f"Added reference [{number}]", f"reference [{number}]", details, "", after)

    async def _remove(self, m: Manuscript, op: ContentOperation) -> tuple[Manuscript, AppliedEdit]:
        ref = PartRef(part=op.part, paragraph=op.paragraph)
        if op.part in ("title", "abstract", "keywords"):
            raise ContentOpError(f"I can't remove the {op.part} — ask me to rewrite it instead")
        name = parts.label(m, ref)
        if op.part.startswith("reference:"):
            return self._remove_reference(m, ref, name)
        index = parts.section_index(m, ref)
        if ref.paragraph is not None:
            before = parts.read_part(m, ref)
            edited = parts.remove_paragraph(m, index, ref.paragraph)
            parts.assert_only_paragraph_removed(m, edited, index, ref.paragraph)
            return edited, AppliedEdit(f"Removed {name}", name, "", before, "")
        edited, count = parts.remove_section(m, index)
        parts.assert_only_section_removed(m, edited, index, count)
        removed = m.sections[index: index + count]
        before = "\n\n".join(f"{s.heading}\n{s.content}" if i else s.content for i, s in enumerate(removed))
        title = f"Removed {name}" + (f" and its {count - 1} subsection(s)" if count > 1 else "")
        return edited, AppliedEdit(title, name, "", before, "")

    def _remove_reference(self, m: Manuscript, ref: PartRef, name: str) -> tuple[Manuscript, AppliedEdit]:
        number = int(ref.part.split(":", 1)[1])
        before = parts.read_part(m, ref)
        cited = parts.citing_parts(m, number)
        if cited:
            places = ", ".join(cited[:3]) + (f" and {len(cited) - 3} more" if len(cited) > 3 else "")
            raise ContentOpError(f"{name} is cited in {places} — remove or change those citations first")
        edited = parts.remove_reference(m, number)
        parts.assert_only_reference_removed(m, edited, number)
        title = f"Removed {name}"
        last = len(m.references)
        if parts.reference_key(m.references[number - 1]) is None and number < last:
            shifted = f"[{number + 1}] → [{number}]" if number + 1 == last else \
                f"[{number + 1}]–[{last}] → [{number}]–[{last - 1}]"
            title += f" — later citations renumbered ({shifted})"
        return edited, AppliedEdit(title, name, "", before, "")

    # ── helpers ───────────────────────────────────────────────

    async def _write(self, m: Manuscript, what: str, instruction: str) -> str:
        text = await self._assistant.write(what, instruction, paper_context(m, self._context_chars), m.content_format)
        if not text.strip():
            raise ContentOpError(f"no text was produced for {what}")
        return text

    @staticmethod
    def _citation_warnings(m: Manuscript, before: str, after: str) -> list[str]:
        warnings = []
        if dropped := parts.dropped_citations(before, after):
            warnings.append(f"The new text no longer cites {', '.join(f'[{c}]' for c in dropped)} — please check.")
        if unknown := sorted(set(parts.unknown_citations(m, after)) - set(parts.unknown_citations(m, before))):
            warnings.append(f"It cites {', '.join(f'[{c}]' for c in unknown)}, which is not in the reference list.")
        return warnings

    @staticmethod
    def _new_text_warnings(m: Manuscript, text: str) -> list[str]:
        warnings = ["Written by AI from your paper — review it before submitting."]
        if unknown := parts.unknown_citations(m, text):
            warnings.append(f"It cites {', '.join(f'[{c}]' for c in unknown)}, which is not in the reference list.")
        if todos := len(_TODO.findall(text)):
            warnings.append(f"It has {todos} [TODO] placeholder(s) for details only you can supply.")
        return warnings
