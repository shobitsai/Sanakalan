"""
impact.py — What changed between two versions, and which checks that invalidates
====================================================================================
Every version the workflow creates records the parts that differ from its
parent (`changed_parts`). Final validation compares the candidate with the
last version each check family actually ran on (`impact`) and re-runs only
what the change could affect:

    change                          invalidates
    ──────────────────────────────  ─────────────────────────────────────────────
    wording (title, abstract,       plagiarism of the changed parts, the council
      keywords, a section)            review, text-scope formatting checks
    references                      the council review, citation checks
    authors / affiliations          the council review, front-matter checks
    layout only (columns, font,     layout-scope formatting checks — nothing else
      journal template)

Formatting is always checked on the exact version (it judges the compiled
LaTeX); a result is never carried from one version to another when anything
it depends on changed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.documents import Manuscript

_FRONT_MATTER = ("title", "authors", "affiliations", "abstract", "keywords", "preamble")
_WORDING = ("title", "abstract", "keywords")  # front-matter fields that are the paper's words
_PEOPLE = ("authors", "affiliations")


def changed_parts(before: Manuscript, after: Manuscript) -> list[str]:
    """Part names that differ: front-matter fields, 'section:<heading>' and 'references'."""
    changed = [name for name in _FRONT_MATTER if getattr(before, name) != getattr(after, name)]
    old = {(s.heading, s.level): s.content for s in before.sections}
    new = {(s.heading, s.level): s.content for s in after.sections}
    for key in [*new, *(k for k in old if k not in new)]:
        if old.get(key) != new.get(key):
            changed.append(f"section:{key[0]}")
    if before.references != after.references:
        changed.append("references")
    return changed


@dataclass(frozen=True)
class Impact:
    """The kinds of change between a checked version and the candidate."""

    wording: tuple[str, ...] = ()       # 'title', 'abstract', 'keywords', 'section:<heading>'
    people: tuple[str, ...] = ()        # 'authors', 'affiliations'
    references: bool = False
    layout: bool = False                # journal / article type / preamble (template, settings)
    notes: tuple[str, ...] = field(default=())

    @property
    def none(self) -> bool:
        return not (self.wording or self.people or self.references or self.layout)

    @property
    def content(self) -> bool:
        """Anything the council judges: the words, the references, who wrote it."""
        return bool(self.wording or self.people or self.references)

    def describe(self) -> str:
        """'the abstract and the “Introduction” section changed' — for summaries."""
        if self.none:
            return "nothing changed"
        parts = [_label(p) for p in self.wording] + list(self.people)
        if self.references:
            parts.append("the references")
        if self.layout:
            parts.append("the layout")
        return (", ".join(parts[:-1]) + " and " + parts[-1] if len(parts) > 1 else parts[0]) + " changed"


def impact(before: Manuscript, after: Manuscript, *, same_template: bool = True) -> Impact:
    """How `after` differs from `before`; `same_template` False when the journal or article type changed."""
    changed = changed_parts(before, after)
    return Impact(
        wording=tuple(p for p in changed if p in _WORDING or p.startswith("section:")),
        people=tuple(p for p in changed if p in _PEOPLE),
        references="references" in changed,
        layout="preamble" in changed or not same_template,
    )


def _label(part: str) -> str:
    if part.startswith("section:"):
        return f"the “{part.removeprefix('section:')}” section"
    return f"the {part}"
