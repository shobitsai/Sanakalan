"""
planner.py — Which edits would resolve the council's issues
==============================================================
The planner reads the paper with an address on every part (`section:3`, its
paragraphs numbered) and the council's issues, and answers with a small set
of targeted edits — or says why an issue needs the author (new experiments,
data only they have). It writes no paper text itself: each edit is drafted
afterwards by the ContentEditor, one part at a time.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod

from langchain_core.messages import HumanMessage, SystemMessage

from app.agent.content_parts import paragraph_texts
from app.documents import Manuscript
from app.llm import AbstractLLMProvider
from app.llm.structured import Usage, ask_structured
from app.review.models import CouncilIssue, CriterionResult
from app.revision.models import RevisionPlanAnswer


class RevisionPlanner(ABC):
    @abstractmethod
    async def plan(self, manuscript: Manuscript, issues: list[CouncilIssue], failed: list[CriterionResult],
                   max_edits: int) -> tuple[RevisionPlanAnswer, Usage]:
        """Targeted edits for `issues` (most important first), at most `max_edits`."""


_PLAN = """You plan the revision of a research paper. A review council found the issues listed below. Decide, for each
issue, whether EDITING THE TEXT can resolve it, and if so plan the smallest edit that does.

What an edit may do:
- rewrite: change one paragraph (give "paragraph") or, rarely, one whole short part (abstract, a section)
- add_paragraph: add one paragraph to a section (e.g. a limitations note, a data-availability statement,
  a justification the paper's own content supports)
- add_section: add a section only when the journal expects one and the paper has none

Rules:
- Edits may only clarify, restructure, qualify or state what the paper already supports. NEVER plan an edit that
  needs new results, numbers, experiments, data, citations or facts the paper does not contain. An issue that
  needs those goes to "not_addressed" with what the author must do.
- NEVER make up details of what the authors did: how hyperparameters were chosen, which data split, which
  preprocessing, seeds, dates, settings, software versions — if the paper does not say it, you do not know it.
  When the paper should state such a detail, plan the sentence with a [TODO: ...] placeholder the author fills in
  (e.g. "Hyperparameters were selected by [TODO: describe the search]"), and say so in the instruction.
- Address major issues and the issues behind failed criteria first; minor issues only when a small edit fixes them.
- One edit per paragraph: when several issues concern the same paragraph, give one edit with all their ids.
  Never rewrite a whole section and also one of its paragraphs.
- Do not make the paper longer for its own sake — a precise sentence beats a new paragraph. Never edit the
  title, keywords or references.
- Use only the outline ids and paragraph numbers shown in the paper below. Every issue id must appear in
  exactly one edit or in "not_addressed".
- At most {max_edits} edits.
- "instruction" tells the writer precisely what to change or add and what must stay (citations, numbers, terms),
  in at most 60 words. "rationale": one short sentence.
"""


def annotated_paper(m: Manuscript, max_chars: int) -> str:
    """The paper with an outline id on every part and numbered paragraphs (shortened to about `max_chars`)."""
    blocks: list[tuple[str, list[str]]] = [("[title] " + m.title, [])]
    if m.abstract:
        blocks.append(("[abstract] Abstract", paragraph_texts(m.abstract)))
    for index, s in enumerate(m.sections):
        heading = s.source_heading.strip() or s.heading
        kind = "section" if s.level <= 1 else f"subsection (level {s.level}, part of the section above)"
        blocks.append((f"[section:{index}] {kind} “{heading}”", paragraph_texts(s.content)))
    total = sum(len(p) for _, ps in blocks for p in ps) or 1
    budget = max_chars - sum(len(h) + 20 for h, _ in blocks)
    out = []
    for header, paragraphs in blocks:
        lines = [header] + (["(no text of its own: see its subsections)"] if not paragraphs and "section:" in header
                            else [])
        for n, p in enumerate(paragraphs, start=1):
            share = max(300, int(budget * len(p) / total)) if total > budget else len(p)
            lines.append(f"  ¶{n}: " + (p if len(p) <= share else p[:share].rsplit(" ", 1)[0] + " […]"))
        out.append("\n".join(lines))
    if m.references:
        out.append(f"[references] {len(m.references)} entries (not editable)")
    return "\n\n".join(out)


def issues_text(issues: list[CouncilIssue], failed: list[CriterionResult]) -> str:
    listed = [{"id": i.id, "severity": i.severity, "criterion": i.criterion, "section": i.section,
               "problem": i.problem, "evidence": i.evidence, "suggestion": i.suggestion} for i in issues]
    below = ", ".join(f"{c.name} ({c.score:.1f})" for c in failed if c.score is not None) or "none"
    return f"CRITERIA BELOW THE PASS MARK: {below}\n\nISSUES\n{json.dumps(listed, ensure_ascii=False, indent=1)}"


class LLMRevisionPlanner(RevisionPlanner):
    def __init__(self, provider: AbstractLLMProvider, max_paper_chars: int) -> None:
        self._model = provider.get_chat_model()
        self._max_paper_chars = max_paper_chars

    async def plan(self, manuscript: Manuscript, issues: list[CouncilIssue], failed: list[CriterionResult],
                   max_edits: int) -> tuple[RevisionPlanAnswer, Usage]:
        ids = ", ".join(["abstract"] * bool(manuscript.abstract) + [f"section:{i}" for i in range(len(manuscript.sections))])
        body = (f"THE PAPER\n{annotated_paper(manuscript, self._max_paper_chars)}\n\n"
                f"VALID \"part\" VALUES (outline ids, never heading text): {ids}\n\n"
                f"THE COUNCIL'S FINDINGS\n{issues_text(issues, failed)}")
        return await ask_structured(self._model, RevisionPlanAnswer,
                                    [SystemMessage(content=_PLAN.format(max_edits=max_edits)),
                                     HumanMessage(content=body)])
