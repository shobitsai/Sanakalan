"""
apply.py — Putting the accepted edits into the paper (no LLM)
================================================================
Each accepted `ProposedEdit` carries the exact text the user reviewed; this
module only places it. New references are appended first (appending shifts
no number), then the edits go in an order where none shifts the address of
one still to come (sections bottom-up, paragraphs last-first). Every step is
checked to have changed nothing but its own part.
"""

from __future__ import annotations

from app.agent import content_parts as parts
from app.agent.content_ops import order_operations
from app.agent.content_parts import PartNotFoundError, PartRef, UnexpectedChangeError
from app.agent.instructions import ContentOperation
from app.documents import Manuscript
from app.revision.models import CITE_TOKEN, ProposedEdit


class RevisionApplyError(ValueError):
    """An accepted edit could not be placed (the paper changed under it)."""


def apply_edits(m: Manuscript, edits: list[ProposedEdit]) -> Manuscript:
    markers: dict[str, str] = {}
    for edit in edits:
        if edit.reference:
            before = m
            m, number = parts.add_reference(m, edit.reference)
            parts.assert_only_reference_added(before, m)
            key = parts.reference_key(m.references[-1])
            markers[edit.id] = f"\\cite{{{key}}}" if key else f"[{number}]"
    position = {id(op): i for i, op in enumerate(order_operations([e.operation for e in edits]))}
    for edit in sorted(edits, key=lambda e: position[id(e.operation)]):
        text = edit.after.replace(CITE_TOKEN, markers.get(edit.id, ""))
        try:
            m = _apply(m, edit.operation, text)
        except (PartNotFoundError, UnexpectedChangeError) as exc:
            raise RevisionApplyError(f"{edit.id} ({edit.title}): {exc}") from exc
    return m


def _apply(m: Manuscript, op: ContentOperation, text: str) -> Manuscript:
    if op.op == "rewrite":
        ref = PartRef(part=op.part, paragraph=op.paragraph)
        edited = parts.replace_part(m, ref, text)
        parts.assert_only_changed(m, edited, ref)
        return edited
    if op.op == "add_paragraph":
        index = parts.section_index(m, PartRef(part=op.part))
        edited, number = parts.insert_paragraph(m, index, op.paragraph, text)
        parts.assert_only_paragraph_inserted(m, edited, index, number)
        return edited
    if op.op == "add_section":
        anchor = PartRef(part=op.part) if op.part and op.part != "references" else None
        at = parts.section_insert_index(m, anchor, op.position)
        level = (m.sections[parts.section_index(m, anchor)].level
                 if anchor is not None and anchor.part.startswith("section:") else 1)
        edited = parts.insert_section(m, at, op.heading, text, level)
        parts.assert_only_section_inserted(m, edited, at)
        return edited
    raise RevisionApplyError(f"The Revision Agent does not make '{op.op}' edits")
