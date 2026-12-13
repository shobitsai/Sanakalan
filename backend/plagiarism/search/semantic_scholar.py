"""
semantic_scholar.py — lane A: Semantic Scholar (keyed).

  search(query)      relevance search, with SPECTER2 vectors and open-access PDF links
  snippets(text)     full-text search: ~500-word passages from papers' bodies
  vectors(cands)     fill in SPECTER2 vectors for up to 500 papers per request

The key allows S2_RATE_LIMIT_RPS (1) request/second on every endpoint, so every call in the
process goes through one limiter, backs off on 429, then tries the anonymous pool once.
Functions never raise: a rate-limited or down source must not stop the check.
"""

import logging
import re
import threading
import time

import httpx

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper

logger = logging.getLogger(__name__)
settings = get_settings()

_S2 = "https://api.semanticscholar.org/graph/v1"
_S2_FIELDS = "title,abstract,url,externalIds,openAccessPdf,embedding.specter_v2"
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)



_s2_lock = threading.Lock()
_s2_last = 0.0


def _s2(method: str, path: str, params: dict | None = None, body: dict | None = None):
    """One rate-limited S2 call. Returns parsed JSON, or None (logged) on failure.

    S2 sometimes throttles a valid key under load (HTTP 429 even at 1 request/second), so:
    exponential backoff (honouring Retry-After), then one last try in the anonymous pool,
    which S2 allows and which is throttled separately."""
    global _s2_last
    key = settings.SEMANTIC_SCHOLAR_API_KEY
    interval = 1.0 / settings.S2_RATE_LIMIT_RPS + 0.05
    attempts = [key] * (settings.S2_MAX_RETRIES + 1) + ([""] if key else [])
    for attempt, use_key in enumerate(attempts):
        with _s2_lock:  # one request at a time, spaced by `interval`, across all threads
            wait = _s2_last + interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            try:
                r = httpx.request(method, _S2 + path, params=params, json=body,
                                  headers={"x-api-key": use_key} if use_key else {}, timeout=_TIMEOUT)
            except httpx.HTTPError as e:
                logger.warning("Semantic Scholar %s network error: %s", path, e)
                return None
            finally:
                _s2_last = time.monotonic()
        if r.status_code == 429:
            retry_after = r.headers.get("retry-after", "")
            time.sleep(float(retry_after) if retry_after.isdigit() else min(2 ** attempt, 8))
            continue
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            logger.warning("Semantic Scholar %s HTTP %d: %s", path, r.status_code, r.text[:200])
            return None
        if not use_key and key:
            logger.info("Semantic Scholar %s answered from the anonymous pool", path)
        return r.json()
    logger.warning("Semantic Scholar %s still rate-limited after %d attempts", path, len(attempts))
    return None


def _s2_paper(p: dict) -> CandidatePaper:
    ext = p.get("externalIds") or {}
    pdf = (p.get("openAccessPdf") or {}).get("url") or (
        f"https://arxiv.org/pdf/{ext['ArXiv']}" if ext.get("ArXiv") else None)
    return CandidatePaper(
        paper_id=p.get("paperId") or "", title=p.get("title") or "", abstract=p.get("abstract"),
        url=p.get("url"), embedding=(p.get("embedding") or {}).get("vector"), source="semantic_scholar",
        pdf_url=pdf or None, doi=(ext.get("DOI") or "").lower() or None)


def search(query: str) -> list[CandidatePaper]:
    """Relevance search."""
    data = _s2("GET", "/paper/search", {"query": query[:300], "limit": min(settings.S2_SEARCH_LIMIT, 100),
                                         "fields": _S2_FIELDS})
    return [_s2_paper(p) for p in (data or {}).get("data", []) if p.get("title")]


def snippets(text: str) -> list[CandidatePaper]:
    """Full-text search: passages (~500 words) from papers' bodies that match `text`."""
    data = _s2("GET", "/snippet/search", {"query": text[:500], "limit": settings.S2_SNIPPET_LIMIT})
    out = []
    for hit in (data or {}).get("data", []):
        paper, snip = hit.get("paper") or {}, hit.get("snippet") or {}
        cid, title, passage = paper.get("corpusId"), paper.get("title"), snip.get("text")
        if not (cid and title and passage):
            continue
        oa = paper.get("openAccessInfo") or {}
        out.append(CandidatePaper(
            paper_id=f"CorpusId:{cid}", title=title, url=f"https://api.semanticscholar.org/CorpusId:{cid}",
            source="semantic_scholar", passages=[passage],
            pdf_url=oa.get("url") if isinstance(oa.get("url"), str) else None))
    return out


def vectors(cands: list[CandidatePaper]) -> int:
    """Fill in SPECTER2 vectors for candidates that lack one, via /paper/batch (500 ids/request).
    Returns how many were filled."""
    def s2_id(c: CandidatePaper) -> str | None:
        if c.paper_id.startswith("CorpusId:"):
            return c.paper_id
        if c.doi:
            return f"DOI:{c.doi}"
        m = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]{4}\.[0-9]{4,5})", c.url or "")
        return f"ARXIV:{m.group(1)}" if m else None

    todo = [(c, i) for c in cands if not c.embedding and (i := s2_id(c))]
    filled = 0
    for start in range(0, len(todo), 500):
        chunk = todo[start:start + 500]
        data = _s2("POST", "/paper/batch", {"fields": "title,abstract,embedding.specter_v2"},
                   {"ids": [i for _, i in chunk]})
        for (c, _), p in zip(chunk, data or []):
            if not p:
                continue
            vec = (p.get("embedding") or {}).get("vector")
            if vec:
                c.embedding = vec
                filled += 1
            if p.get("abstract") and not c.abstract:
                c.abstract = p["abstract"]
    return filled
