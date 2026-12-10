"""
impact.py — Which parts of the paper changed between two versions
=====================================================================
The seed of impact analysis (Phase 7): every version the workflow creates
records the parts that differ from its parent, so later checks can re-run
only where the text changed (e.g. a plagiarism re-check of changed sections).
"""

from __future__ import annotations

from app.documents import Manuscript

_FRONT_MATTER = ("title", "authors", "affiliations", "abstract", "keywords", "preamble")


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
