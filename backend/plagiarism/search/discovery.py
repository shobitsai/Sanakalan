"""
discovery.py — discover candidate sources: two lanes in parallel, then merge.

  Lane A  Semantic Scholar (one worker: its calls are rate-limited to 1/second anyway)
          - relevance search for each of Claude's queries and for the title
          - full-text snippet search for each claim and distinctive sentence
  Lane B  Tavily (DISCOVERY_WORKERS workers)
          - keyword search for each query
          - exact quoted-phrase search for distinctive sentences + the abstract's first sentence

Results are merged (same DOI or near-identical title → one candidate keeping the best abstract,
PDF link, vector and all full-text passages), then missing SPECTER2 vectors are fetched in one
/paper/batch call.
"""

import logging
import re
from difflib import SequenceMatcher
from concurrent.futures import ThreadPoolExecutor
from typing import Callable


from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper, ExtractionResult
from plagiarism.search import semantic_scholar as s2
from plagiarism.search import web

logger = logging.getLogger(__name__)
settings = get_settings()

Job = tuple[str, Callable[[], list[CandidatePaper]]]


_LANE = {"semantic_scholar": "semantic_scholar", "s2_fulltext": "semantic_scholar",
         "web": "web", "web_exact": "web"}


def _norm_title(t: str) -> str:
    """Title without web decorations: "[1706.03762] Title", "Title - NIPS", "Title | CVPR 2016"."""
    t = re.sub(r"^\[[^\]]*\]\s*", "", t or "")
    t = re.split(r"\s+[|–—-]\s+", t)[0]
    return re.sub(r"[^a-z0-9 ]", "", t.lower()).strip()


def merge(cands: list[CandidatePaper]) -> list[CandidatePaper]:
    """De-duplicate by DOI or by near-identical title (>= 95 token-sort similarity)."""
    merged: list[CandidatePaper] = []
    by_doi: dict[str, CandidatePaper] = {}
    for c in cands:
        nt = _norm_title(c.title)
        hit = by_doi.get(c.doi) if c.doi else None
        if hit is None and len(nt) > 15:
            key = " ".join(sorted(nt.split()))
            hit = next((m for m in merged if SequenceMatcher(
                None, key, " ".join(sorted(_norm_title(m.title).split()))).ratio() >= 0.95), None)
        if hit is None:
            merged.append(c.model_copy(deep=True))
            if c.doi:
                by_doi[c.doi] = merged[-1]
            continue
        if c.source != "web" and len(c.abstract or "") > len(hit.abstract or ""):
            hit.abstract = c.abstract
        hit.embedding = hit.embedding or c.embedding
        hit.pdf_url = hit.pdf_url or c.pdf_url
        hit.doi = hit.doi or c.doi
        hit.passages += [p for p in c.passages if p not in hit.passages]
        hit.found_by = sorted(set(hit.found_by) | set(c.found_by))
        if hit.source == "web" and c.source != "web":  # prefer the scholarly record
            hit.source, hit.url, hit.paper_id = c.source, c.url or hit.url, c.paper_id
        if c.doi:
            by_doi[c.doi] = hit
    return merged


def _first_sentence(text: str) -> str:
    return re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0]


def _run(jobs: list[Job], workers: int) -> list[tuple[str, list[CandidatePaper]]]:
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        return list(zip([n for n, _ in jobs], pool.map(lambda j: j[1](), jobs)))


def discover(ex: ExtractionResult) -> tuple[list[CandidatePaper], dict[str, int]]:
    """All candidates for the paper, plus how many each lane returned."""
    queries = ex.search_queries or [ex.extracted_title, " ".join(ex.claims[0].split()[:15])]
    phrases = [s for s in ex.key_sentences[:4] + [_first_sentence(ex.extracted_abstract)] if len(s.split()) >= 8]

    lane_a: list[Job] = []
    if settings.lane("semantic_scholar"):
        lane_a += [("semantic_scholar", lambda q=q: s2.search(q))
                   for q in queries[:settings.S2_MAX_QUERIES]]
        if ex.extracted_title:
            lane_a.append(("semantic_scholar", lambda: s2.search(ex.extracted_title)))
        lane_a += [("s2_fulltext", lambda t=t: s2.snippets(t))
                   for t in (ex.claims + ex.key_sentences)[:settings.S2_MAX_SNIPPET_QUERIES]]

    lane_b: list[Job] = []
    if not settings.lane("web"):
        pass
    elif web.enabled():
        lane_b += [("web", lambda q=q: web.search(q)) for q in queries]
        lane_b += [("web_exact", lambda s=" ".join(s.split()[:32]): web.search(s, exact=True)) for s in phrases]
    else:
        logger.warning("TAVILY_API_KEY not set: the web lane is skipped")

    with ThreadPoolExecutor(max_workers=2) as lanes:
        fut_a = lanes.submit(_run, lane_a, 1)
        fut_b = lanes.submit(_run, lane_b, settings.DISCOVERY_WORKERS)
        results = fut_a.result() + fut_b.result()

    counts: dict[str, int] = {}
    found: list[CandidatePaper] = []
    for name, hits in results:
        counts[name] = counts.get(name, 0) + len(hits)
        for h in hits:
            h.found_by = [_LANE[name]]
        found += hits
    candidates = merge([c for c in found if c.title])
    filled = s2.vectors(candidates) if settings.lane("semantic_scholar") else 0
    logger.info("Discovery: %d results %s → %d unique candidates (%d vectors via /paper/batch)",
                len(found), counts, len(candidates), filled)
    return candidates, counts
