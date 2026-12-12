"""
apply.py — Place the accepted rewrites, and nothing else
===========================================================
Each accepted paragraph replaces exactly the paragraph it was written for —
and only if that paragraph still reads as it did when it was rewritten. The
result is verified: outside the accepted parts the paper is byte-for-byte the
same.
"""

from __future__ import annotations

from app.agent import content_parts as parts
from app.agent.content_parts import PartNotFoundError, PartRef, UnexpectedChangeError
from app.documents import Manuscript
from app.humanisation.models import PartChange


class HumanisationApplyError(ValueError):
    pass


def apply_style(m: Manuscript, accepted: list[PartChange]) -> Manuscript:
    revised = m
    for change in accepted:
        before_part = revised
        for p in change.changed():
            ref = PartRef(part=change.part, paragraph=p.number)
            try:
                if parts.read_part(revised, ref).strip() != p.before.strip():
                    raise HumanisationApplyError(f"{change.label}, paragraph {p.number} changed since it was rewritten")
                revised = parts.replace_part(revised, ref, p.after)
            except PartNotFoundError as exc:
                raise HumanisationApplyError(f"{change.label}, paragraph {p.number}: {exc}") from exc
        try:
            parts.assert_only_changed(before_part, revised, PartRef(part=change.part))
        except UnexpectedChangeError as exc:
            raise HumanisationApplyError(f"{change.label}: {exc}") from exc
    return revised
