"""
web.py — lane B: the open web through Tavily.

  search(query, exact)  keyword search, or an exact quoted phrase (finds copies anywhere)
  extract(url)          a page's main text (fallback when our own fetcher can't read it)

Without TAVILY_API_KEY both return nothing and the pipeline reports the web lane as off.
"""

import logging

import httpx

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper

logger = logging.getLogger(__name__)
settings = get_settings()


def enabled() -> bool:
    return bool(settings.TAVILY_API_KEY)


def _post(endpoint: str, body: dict) -> dict:
    r = httpx.post(f"https://api.tavily.com/{endpoint}", json=body, timeout=60,
                   headers={"Authorization": f"Bearer {settings.TAVILY_API_KEY}"})
    r.raise_for_status()
    return r.json()


def search(query: str, exact: bool = False) -> list[CandidatePaper]:
    """Tavily web search. exact=True searches the text as a quoted phrase."""
    if not enabled():
        return []
    q = f'"{query.strip()[:350]}"' if exact else query[:400]
    try:
        res = _post("search", {"query": q, "search_depth": settings.TAVILY_SEARCH_DEPTH,
                               "max_results": settings.TAVILY_MAX_RESULTS})
    except Exception as e:  # network, quota, bad key: never fatal
        logger.warning("Tavily search error: %s", e)
        return []
    return [CandidatePaper(paper_id=h["url"], title=h.get("title") or h["url"], abstract=h.get("content"),
                           url=h["url"], source="web")
            for h in res.get("results", []) if h.get("url")]


def extract(url: str) -> str | None:
    """Main text of a page via Tavily Extract (None if unavailable)."""
    if not enabled():
        return None
    try:
        res = _post("extract", {"urls": [url], "extract_depth": settings.TAVILY_EXTRACT_DEPTH, "format": "text"})
    except Exception as e:
        logger.warning("Tavily extract error for %s: %s", url, e)
        return None
    return next((r.get("raw_content") for r in res.get("results", []) if r.get("raw_content")), None)
