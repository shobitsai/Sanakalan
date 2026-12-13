"""
checker.py — The plagiarism checker (plagiarism/, by K Rohit Reddy) as the workflow's SimilarityEngine
=========================================================================================================
Sends the paper's text to `plagiarism.analyze()`, which searches Semantic Scholar and the web
(Tavily), opens the closest sources, compares them sentence by sentence and has Claude label each
source. Its report maps onto SimilarityReport here:

    flagged source + matching sentence pair  →  one finding, placed in the part of the paper it's in
    copied (5-word sequences shared)         →  method "exact" / "near_exact"
    reworded (meaning matches)               →  method "paraphrase"
    same idea, no matching sentence          →  method "idea", for the paper as a whole (the abstract)
    source in the paper's own references     →  label "cited_too_close", otherwise "uncited"

Re-checks (`only_parts`) send the title, the abstract and the changed parts — the first two give the
search its context — and keep only findings in the changed parts.

The check is blocking (PyTorch, HTTP, `claude -p`), so it runs in a worker thread. Any failure is
reported as "not run" with the reason; it never stops the workflow.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from dataclasses import dataclass
from typing import Any, Callable, Optional

from app.documents import Manuscript
from app.similarity.models import SimilarityFinding, SimilarityReport
from app.similarity.ports import SimilarityEngine

logger = logging.getLogger(__name__)

ENGINE = "plagiarism-checker"
_MIN_TEXT = 200  # the checker refuses shorter text


@dataclass(frozen=True)
class _Part:
    key: str     # 'title' / 'abstract' / 'section:<heading>' (the names impact.py uses)
    label: str   # 'the abstract' / 'section “2 Methods”'
    text: str


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _parts(manuscript: Manuscript) -> list[_Part]:
    parts = [_Part("title", "the title", manuscript.title), _Part("abstract", "the abstract", manuscript.abstract)]
    parts += [_Part(f"section:{s.heading}", f"section “{s.heading}”", s.content) for s in manuscript.sections]
    return [p for p in parts if p.text.strip()]


def _paper_text(parts: list[_Part]) -> str:
    return "\n\n".join(p.text if p.key == "title" else
                       (f"Abstract\n{p.text}" if p.key == "abstract" else f"{p.key.removeprefix('section:')}\n{p.text}")
                       for p in parts)


def _load_analyze() -> Callable[..., Any]:
    from plagiarism import analyze  # imported on first use: it loads PyTorch

    return analyze


class PlagiarismCheckerEngine(SimilarityEngine):
    name = ENGINE

    def __init__(self, analyze: Optional[Callable[..., Any]] = None, timeout_seconds: float = 1200) -> None:
        self._analyze = analyze
        self._timeout = timeout_seconds

    async def check(
        self, manuscript: Manuscript, version_id: str, only_parts: Optional[list[str]] = None
    ) -> SimilarityReport:
        parts = _parts(manuscript)
        wanted = [p for p in parts if only_parts is None or p.key in only_parts]
        if not wanted:
            return SimilarityReport(engine=self.name, available=True, summary="None of the changed parts has text.")
        context = [p for p in parts if p.key in ("title", "abstract") and p not in wanted]
        text = _paper_text(context + wanted)
        if len(_flat(text)) < _MIN_TEXT:
            return _not_run(f"there is too little text to check ({len(_flat(text))} characters).")

        try:
            analyze = self._analyze or _load_analyze()
            report = await asyncio.wait_for(asyncio.to_thread(
                analyze, text=text, task_id=version_id, on_status=lambda m: logger.info("plagiarism %s: %s", version_id, m)),
                timeout=self._timeout)
        except asyncio.TimeoutError:
            return _not_run(f"it did not finish within {self._timeout:.0f} s.")
        except Exception as exc:  # noqa: BLE001 — a failed check is recorded as not run, never fatal
            logger.warning("Plagiarism check failed: %s", exc, exc_info=True)
            return _not_run(str(exc) or type(exc).__name__)
        if getattr(report, "status", "completed") == "error":
            return _not_run(report.error_message or "the checker reported an error.")
        return _to_report(report, wanted, manuscript.references)


def _not_run(reason: str) -> SimilarityReport:
    return SimilarityReport(engine=ENGINE, available=False, limitations=[f"The plagiarism check did not run: {reason}"])


def _thresholds() -> tuple[float, float]:
    from plagiarism.config import get_settings

    s = get_settings()
    return s.LEXICAL_THRESHOLD, s.TIER2_THRESHOLD


def _to_report(report: Any, parts: list[_Part], references: list[str]) -> SimilarityReport:
    lexical_min, semantic_min = _thresholds()
    refs = [_flat(r) for r in references]
    findings: dict[str, SimilarityFinding] = {}  # one per passage of the paper: the strongest match
    for source in (s for s in report.verified_sources if s.is_flagged):
        title = source.matched_paper_title
        cited = len(_flat(title)) > 12 and any(_flat(title) in r for r in refs)
        placed = 0
        for e in source.evidence:
            if e.lexical_score < lexical_min and e.semantic_score < semantic_min:
                continue  # a weak pair: shown in the checker's report, not a decision for the author
            part = next((p for p in parts if _flat(e.upload_passage) in _flat(p.text)), None)
            if part is None:
                continue  # e.g. one of the claims Claude summarised, not text of the paper
            placed += 1
            score = max(e.lexical_score, e.semantic_score)
            if (old := findings.get(_flat(e.upload_passage))) is not None and old.score >= score:
                continue
            method = ("exact" if e.lexical_score >= 0.9 else "near_exact") if e.lexical_score >= lexical_min \
                else "paraphrase"
            findings[_flat(e.upload_passage)] = SimilarityFinding(
                id=_id(title, e.upload_passage), part=part.label, text=e.upload_passage, source_title=title,
                source_url=source.matched_paper_url, source_text=e.source_passage, score=min(1.0, round(score, 3)),
                method=method, label="cited_too_close" if cited else "uncited")
        abstract = next((p for p in parts if p.key == "abstract"), None)
        if not placed and abstract is not None:  # the same idea, with no sentence to point at
            findings[f"idea:{title}"] = SimilarityFinding(
                id=_id(title, "idea"), part="the paper as a whole", text=abstract.text, source_title=title,
                source_url=source.matched_paper_url, source_text=source.matched_paper_abstract or "",
                score=min(1.0, round(source.similarity_score, 3)), method="idea",
                label="cited_too_close" if cited else "uncited")

    limitations = []
    if not report.verified_sources and not report.tier1_matches:
        limitations.append("No candidate sources were found, so nothing could be compared.")
    return SimilarityReport(
        engine=ENGINE, available=True, similarity_index=round(report.text_match_percent / 100, 4),
        plagiarism_percent=report.plagiarism_percent, summary=report.final_judgement,
        findings=sorted(findings.values(), key=lambda f: -f.score), limitations=limitations)


def _id(source_title: str, passage: str) -> str:
    """Stable across versions, so a decision on a passage follows it."""
    return "P" + hashlib.sha1(f"{_flat(source_title)}|{_flat(passage)}".encode()).hexdigest()[:8]
