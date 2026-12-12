"""
context.py — What the council reads, and how its answers are checked
=======================================================================
* `paper_text`: the manuscript as reviewers read it — title, abstract,
  keywords, sections (by name) and references — within a character budget.
  A long paper is shortened per section (each keeps its opening share), so
  every section is still seen; the report says the paper was shortened.
* `requirements_text`: the journal, article type and the requirements the
  paper must meet (the profile with the user's approved overrides).
* `content_hash`: the paper text + journal + requirements a review is based
  on — the same hash means the same review applies (e.g. formatting changed
  only the layout).
* `match_section` / `evidence_found`: an issue must name a real section and
  its quote must occur in the paper; otherwise it is kept, marked honestly.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Optional

from app.documents.models import Manuscript
from app.journals.models import JournalRequirements
from app.requirements.parser import occurs_in
from app.requirements.settings import SETTINGS
from app.review.models import WHOLE_PAPER

FRONT_PARTS = ["title", "abstract", "keywords"]
BACK_PARTS = ["references"]


@dataclass(frozen=True)
class ReviewInput:
    manuscript: Manuscript
    requirements: JournalRequirements
    session_id: str
    version_id: str
    run_id: Optional[str] = None
    formatting_status: Optional[str] = None  # the formatting checks' ledger status for this version, if any
    formatting_summary: str = ""


def section_names(manuscript: Manuscript) -> list[str]:
    """Every name an issue may point at."""
    return [*FRONT_PARTS, *(s.heading for s in manuscript.sections), *BACK_PARTS, WHOLE_PAPER]


def _words(text: str) -> int:
    return len(text.split())


def _sections(manuscript: Manuscript) -> list[tuple[str, str]]:
    """(title, body) per section: headings as the paper numbers them, subsections marked as such, and a
    heading whose text is all in its subsections said to be so (not read as an empty section)."""
    found = manuscript.sections
    out = []
    for i, s in enumerate(found):
        heading = s.source_heading.strip() or s.heading
        title = (f"SECTION “{heading}”" if s.level <= 1
                 else f"{'  ' * (s.level - 1)}SUBSECTION “{heading}” (part of the section above)")
        body = s.content
        if not body.strip() and i + 1 < len(found) and found[i + 1].level > s.level:
            body = "(no text of its own: its content is in the subsections that follow)"
        out.append((title, body))
    return out


def paper_text(manuscript: Manuscript, max_chars: int) -> tuple[str, bool]:
    """The paper as reviewers read it, and whether it had to be shortened to fit `max_chars`."""
    head = [f"TITLE: {manuscript.title or '(none)'}",
            f"ABSTRACT ({_words(manuscript.abstract)} words):\n{manuscript.abstract or '(none)'}",
            f"KEYWORDS: {', '.join(manuscript.keywords) or '(none)'}"]
    references = (f"REFERENCES ({len(manuscript.references)}):\n"
                  + "\n".join(f"[{i}] {r}" for i, r in enumerate(manuscript.references, start=1)))
    sections = _sections(manuscript)

    def build(bodies: list[str], refs: str) -> str:
        parts = head + [f"{title}:\n{body}" for (title, _), body in zip(sections, bodies)] + [refs]
        return "\n\n".join(parts)

    full = build([body for _, body in sections], references)
    if len(full) <= max_chars:
        return full, False
    # shorten: references to their first lines, then every section to its share of what is left
    refs = references if len(references) <= max_chars // 10 else references[: max_chars // 10] + "\n[... more references]"
    fixed = len(build(["" for _ in sections], refs))
    budget = max(max_chars - fixed, 200 * max(1, len(sections)))
    total = sum(len(body) for _, body in sections) or 1
    bodies = []
    for _, body in sections:
        share = max(200, int(budget * len(body) / total))
        bodies.append(body if len(body) <= share else
                      body[:share].rsplit(" ", 1)[0] + f" [... {len(body) - share} characters of this section omitted]")
    return build(bodies, refs), True


# presentation-only settings: they change how the paper looks, not what the council judges
_PRESENTATION = frozenset({"columns", "font_size_pt", "line_spacing", "paper", "line_numbers"})


def requirements_text(requirements: JournalRequirements, presentation: bool = True) -> str:
    """The requirements as the council reads them (`presentation` False: without layout-only settings)."""
    lines = [f"Journal: {requirements.name} ({requirements.publisher})",
             f"Article type: {requirements.article_type_label}"]
    for key, setting in SETTINGS.items():
        if not presentation and key in _PRESENTATION:
            continue
        value = setting.current(requirements)
        if value is not None and not (isinstance(value, bool) and value is False):
            lines.append(f"- {setting.label}: {setting.describe(value)}")
    structure = requirements.structure
    if structure.required_sections:
        lines.append(f"- required sections: {', '.join(structure.required_sections)}")
    if requirements.mandatory_statements:
        lines.append(f"- mandatory statements: {', '.join(requirements.mandatory_statements)}")
    lines.extend(f"- guidance: {g}" for g in requirements.guidance)
    return "\n".join(lines)


def content_hash(manuscript: Manuscript, requirements: JournalRequirements) -> str:
    """Identifies what a review depends on: the paper's words and the content rules it is judged against
    (not layout-only settings — two columns instead of one does not change the council's verdict)."""
    paper = manuscript.model_dump(include={"title", "authors", "abstract", "keywords", "sections", "references"})
    payload = json.dumps({"paper": paper, "requirements": requirements_text(requirements, presentation=False)},
                         sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"^\s*[\divx.]+\s+", "", name.casefold())).strip()


def match_section(name: str, names: list[str]) -> str:
    """The listed section `name` refers to ('3 Methods', 'the methods section' → 'Methods'), else whole paper."""
    wanted = _key(name).removeprefix("the ").removesuffix(" section").strip()
    if not wanted:
        return WHOLE_PAPER
    keyed = {_key(n): n for n in names}
    if wanted in keyed:
        return keyed[wanted]
    for key, original in keyed.items():  # 'Proposed method' ↔ 'Method', 'Related work' ↔ 'Related work and gaps'
        if key and (key in wanted or wanted in key):
            return original
    return WHOLE_PAPER


def evidence_found(evidence: str, paper: str) -> bool:
    return occurs_in(evidence.strip().strip('"“”'), paper)
