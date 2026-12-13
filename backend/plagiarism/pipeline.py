"""
pipeline.py — the plagiarism check as one plain function.

    report = analyze(pdf_bytes, on_status=print)

No Redis or Celery needed: the Celery worker wraps this, and any other host (tests, the
Sankalan platform) can call it directly. Every limit and threshold comes from config.py (.env).

  1. extract     Claude reads the paper: title, abstract (from the PDF), claims, queries, sentences
  2. discover    two lanes in parallel: Semantic Scholar (search + full-text snippets) and
                 Tavily (keywords + exact phrases); merged; SPECTER2 vectors via /paper/batch
  3. score       SPECTER2 similarity of every candidate to the paper (ranking only)
  4. pre-screen  align every candidate's abstract / snippet / S2 passages with the paper
  5. verify      open the top sources' full text and align passage by passage → Evidence
  6. review      Claude labels each verified source from the evidence, suggests searches
  7. web agent   Tavily agent chases what the sweep missed (bounded; only adds sources)
  8. decide      code flags a source only when evidence supports it; Claude cannot flag alone
"""

import logging
import re
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper, ExtractionResult, FinalReport, MatchResult
from plagiarism.search import web
from plagiarism.review.reviewer import final_verdict, review_sources
from plagiarism.llm.claude import LLMError
from plagiarism.extract import extract_document, pdf_text
from plagiarism.search.discovery import _norm_title, discover
from plagiarism.verify.specter import score_documents
from plagiarism.verify.align import align, embed, sentences
from plagiarism.verify.fetch import fetch_full_text
from plagiarism.review.web_agent import run_web_agent

logger = logging.getLogger(__name__)
settings = get_settings()

SERIOUS = ("copied", "paraphrased", "same_idea")
_SEVERITY = {"copied": 0, "paraphrased": 1, "same_idea": 2, "related": 3, "unrelated": 4, None: 5}


def _upload_sentences(ex: ExtractionResult, text: str) -> list[str]:
    seen, out = set(), []
    for s in sentences(ex.extracted_abstract) + ex.claims + sentences(text):
        if s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out[:settings.MAX_UPLOAD_SENTENCES]


def _key(c) -> tuple[str, str]:
    if isinstance(c, CandidatePaper):
        return (c.title, c.url or "")
    return (c.matched_paper_title, c.matched_paper_url or "")


def _known_text(c: CandidatePaper) -> str:
    """What we know of a candidate without fetching it: title, abstract, S2 full-text passages."""
    return "\n".join([f"{c.title}.", c.abstract or ""] + c.passages)


def _verify(ex, cands, doc_scores, sents, vecs, on_status) -> list[MatchResult]:
    """Pre-screen every candidate on what we already know, then fetch + align the top ones."""
    pre = []
    for c in cands:
        ev = align(sents, vecs, _known_text(c), max_pairs=6)
        best_lex = max((e.lexical_score for e in ev), default=0.0)
        best_sem = max((e.semantic_score for e in ev), default=0.0)
        pre.append((max(doc_scores.get(_key(c), 0.0), best_sem, min(1.0, best_lex * 1.5)), c))
    pre.sort(key=lambda t: t[0], reverse=True)
    shortlist = [c for score, c in pre if score >= settings.PRESCREEN_MIN_SCORE][:settings.MAX_SOURCES_TO_VERIFY]
    if not shortlist:
        return []

    on_status(f"[Opening {len(shortlist)} sources to verify their full text...]")
    with ThreadPoolExecutor(max_workers=settings.DISCOVERY_WORKERS) as pool:
        texts = list(pool.map(fetch_full_text, shortlist))

    verified = []
    for c, full in zip(shortlist, texts):
        evidence = align(sents, vecs, full + "\n" + "\n".join(c.passages) if full else _known_text(c))
        verified.append(MatchResult(
            source_text=ex.extracted_abstract,
            matched_paper_title=c.title, matched_paper_abstract=c.abstract, matched_paper_url=c.url,
            similarity_score=doc_scores.get(_key(c), 0.0), is_flagged=False,
            matched_source=c.source, found_by=c.found_by, evidence=evidence, full_text_checked=bool(full)))
    return verified


def decide(m: MatchResult) -> bool:
    """Code has the last word: no flag without evidence."""
    lexical_pairs = sum(e.lexical_score >= settings.LEXICAL_THRESHOLD for e in m.evidence)
    semantic_pairs = sum(e.semantic_score >= settings.TIER2_THRESHOLD for e in m.evidence)
    if lexical_pairs >= settings.MIN_LEXICAL_PAIRS:        # several sentences copied word for word
        if m.verdict not in SERIOUS:
            m.verdict = "copied"
        m.basis = "copied_text"
        return True
    if m.verdict is None:                                   # no review: evidence-only fallback
        flagged = semantic_pairs >= settings.MIN_SEMANTIC_PAIRS and m.similarity_score >= settings.TIER1_THRESHOLD
        m.basis = "paraphrased_passages" if flagged else None
        return flagged
    if m.verdict not in SERIOUS:
        return False
    if lexical_pairs or semantic_pairs:
        m.basis = "copied_text" if lexical_pairs else "paraphrased_passages"
        return True
    # No matching sentences: Claude judged the whole paper to be the same idea. Only accepted when the
    # papers are also near-identical as a whole, and labelled as a judgement in the report.
    if m.similarity_score >= settings.TIER1_THRESHOLD:
        m.basis = "reviewer_judgement"
        return True
    return False


def group_copies(verified: list[MatchResult]) -> list[MatchResult]:
    """Report each copied work once. A flagged web page is folded into an earlier flagged source's
    also_found_at when it is
      - another copy with the same title (e.g. Wikipedia mirrors), or
      - a mirror carrying the same matched passages as a flagged scholarly paper, or
      - a page flagged only on Claude's judgement (a blog or primer about the work) while the
        scholarly paper itself is flagged.
    `verified` must already be sorted most serious first."""
    web = ("web", "web_agent")
    scholarly = [m for m in verified if m.is_flagged and m.matched_source not in web]
    kept: list[MatchResult] = []
    for m in verified:
        host = None
        if m.is_flagged and m.matched_source in web:
            mine = {e.upload_passage for e in m.evidence}
            title = _norm_title(m.matched_paper_title)
            host = next((p for p in kept if p.is_flagged and len(title) > 8 and _norm_title(p.matched_paper_title) == title), None)
            host = host or next((p for p in scholarly if mine and
                                 len(mine & {e.upload_passage for e in p.evidence}) >= 0.6 * len(mine)), None)
            if host is None and m.basis == "reviewer_judgement" and scholarly:
                host = scholarly[0]
        if host is None:
            kept.append(m)
        else:
            host.also_found_at.append(m.matched_paper_url or m.matched_paper_title)
            host.found_by = sorted(set(host.found_by) | set(m.found_by))

    copies = {id(m): len(m.also_found_at) for m in kept}   # pages folded in, before de-duplication
    # Flagged first, most serious first; among equals, academic records and widely copied sources lead.
    kept.sort(key=lambda m: (not m.is_flagged, _SEVERITY.get(m.verdict, 5), m.matched_source in web,
                             -copies[id(m)], -len(m.evidence)))

    # Second pass: a flagged web page carrying mostly the same matched passages as a source listed
    # before it is another copy of that text (e.g. a repost of the Wikipedia article).
    final: list[MatchResult] = []
    for m in kept:
        mine = {e.upload_passage for e in m.evidence}
        host = next((p for p in final if m.is_flagged and p.is_flagged and m.matched_source in web and mine
                     and len(mine & {e.upload_passage for e in p.evidence}) >= 0.6 * len(mine)), None)
        if host is None:
            final.append(m)
        else:
            host.also_found_at += [m.matched_paper_url or m.matched_paper_title, *m.also_found_at]
            host.found_by = sorted(set(host.found_by) | set(m.found_by))

    for m in final:  # one entry per page: http/https, mobile and trailing-slash variants are the same
        own, seen, unique = _url_key(m.matched_paper_url or ""), set(), []
        for u in m.also_found_at:
            if (k := _url_key(u)) not in seen and k != own:
                seen.add(k)
                unique.append(u)
        m.also_found_at = unique
    return final


def _url_key(url: str) -> str:
    u = re.sub(r"^https?://(www\.|m\.)?", "", url.strip().lower())
    u = re.sub(r"\.m\.wikipedia", ".wikipedia", u)
    return u.rstrip("/")


def analyze(pdf_bytes: bytes | None = None, on_status: Callable[[str], None] = lambda _m: None,
            task_id: str = "local", *, text: str | None = None) -> FinalReport:
    """Check a paper given as a PDF, or as plain `text` (Sankalan passes its manuscript as text)."""
    t0 = time.monotonic()
    report_status = on_status

    def on_status(message: str) -> None:  # noqa: F811 — every status line carries elapsed time
        report_status(f"{message} (+{time.monotonic() - t0:.0f}s)")

    text = text if text is not None else pdf_text(pdf_bytes)
    on_status("[Reading the paper with Claude...]")
    ex = extract_document(pdf_bytes, text)
    on_status(f"[Extraction complete — abstract {len(ex.extracted_abstract)} chars, "
              f"{len(ex.claims)} claims, {len(ex.search_queries)} queries]")

    web_on = settings.lane("web") and web.enabled()
    on_status("[Searching: " + " + ".join(
        (["Semantic Scholar"] if settings.lane("semantic_scholar") else []) + (["web (Tavily)"] if web_on else []))
        + (" — web search is off (no TAVILY_API_KEY)" if settings.lane("web") and not web_on else "") + "...]")
    cands, counts = discover(ex)
    on_status(f"[Found {len(cands)} unique candidate sources: "
              + ", ".join(f"{k} {v}" for k, v in counts.items()) + "]")
    report = FinalReport(task_id=task_id, extracted_title=ex.extracted_title,
                         extracted_abstract=ex.extracted_abstract, claims=ex.claims, sources_searched=counts,
                         search_queries=ex.search_queries, key_sentences=ex.key_sentences)

    tier1: list[MatchResult] = []
    doc_scores: dict = {}
    verified: list[MatchResult] = []
    sents = _upload_sentences(ex, text)
    vecs = embed(sents)
    if cands:
        on_status("[Scoring document similarity (SPECTER2)...]")
        tier1 = score_documents(ex.extracted_title, ex.extracted_abstract, cands)
        doc_scores = {_key(m): m.similarity_score for m in tier1}
        verified = _verify(ex, cands, doc_scores, sents, vecs, on_status)

    summary = ""
    try:
        hints: list[str] = []
        if verified:
            on_status(f"[Claude is reviewing the evidence from {len(verified)} sources...]")
            labels, summary, hints = review_sources(ex, verified)
            for i, (verdict, why) in labels.items():
                verified[i].verdict, verified[i].ai_reasoning = verdict, why
        if web_on and settings.WEB_AGENT_ENABLED:
            on_status("[Web agent (Tavily) is looking for what the sweep missed...]")
            found = run_web_agent(ex, sents, vecs, verified, hints, on_status)
            counts["web_agent"] = len(found)
            verified += found
    except LLMError as e:
        logger.warning("Claude unavailable: %s", e)
        on_status(f"[Claude unavailable ({e}) — using evidence-only rules]")

    for m in verified:
        m.is_flagged = decide(m)
    verified.sort(key=lambda m: (not m.is_flagged, _SEVERITY.get(m.verdict, 5),
                                 -max((e.lexical_score for e in m.evidence), default=0.0),
                                 -m.similarity_score))
    matched = {e.upload_passage for m in verified if m.is_flagged for e in m.evidence}  # before folding copies
    verified = group_copies(verified)

    flagged = {_key(m): m for m in verified if m.is_flagged}
    tier1 = sorted(tier1, key=lambda m: m.similarity_score, reverse=True)[:30]
    for m in tier1:
        if (v := flagged.get(_key(m))) is not None:
            m.is_flagged, m.ai_reasoning, m.verdict = True, v.ai_reasoning, v.verdict

    # Measured: share of the paper's words in sentences matching a flagged source.
    words = lambda s: len(s.split())  # noqa: E731
    text_pct = round(100 * sum(map(words, matched)) / max(1, sum(map(words, sents))), 1)
    pct = text_pct
    if not cands and not verified:
        summary = ("No candidate sources were found, so nothing could be compared. "
                   "Treat this as unverified, not as proof of originality.")
    elif not flagged:
        pct = 0.0
        summary = summary or f"No copied, reworded or same-idea source found among {len(verified)} sources checked."
    else:
        try:  # Claude's aggregated result over all the evidence, bounded by what was measured
            on_status("[Claude is writing the final plagiarism result...]")
            claude_pct, summary = final_verdict(ex, list(flagged.values()), text_pct)
            pct = min(100.0, max(text_pct, round(claude_pct, 1)))
        except LLMError as e:
            logger.warning("Final verdict unavailable: %s", e)
            summary = summary or f"{len(flagged)} source(s) show verified overlap with this paper."
    report.tier1_matches, report.verified_sources = tier1, verified
    report.sources_searched, report.is_novel, report.final_judgement = counts, not flagged, summary
    report.plagiarism_percent, report.text_match_percent = pct, text_pct
    report.sentences_checked = len(sents)
    report.sentences_matched = len(matched)
    return report
