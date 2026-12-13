"""
citations.py — The bibliography entry of a source the author chose to cite
==============================================================================
For a plagiarism finding answered "cite", the Revision Agent needs the
source's details to add it to the reference list. `CitationLookup` finds
them by the source's title; the Semantic Scholar adapter accepts a match
only when its title is the one asked for (a wrong reference is worse than
none — the edit then says the entry was built from the title alone).

A flagged web page is often a copy of a paper ("【DAILY READING】Deep
Residual Learning for Image Recognition | washing"): the lookup also tries
the paper title inside it, so the reference cites the original work.
"""

from __future__ import annotations

import asyncio
import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class FoundSource:
    title: str
    details: str  # authors, title, venue, year, DOI — what the entry is formatted from
    url: Optional[str] = None


class CitationLookup(ABC):
    @abstractmethod
    async def find(self, title: str, url: Optional[str] = None) -> Optional[FoundSource]:
        """The source called `title`, or None when it cannot be identified."""


class NoCitationLookup(CitationLookup):
    async def find(self, title: str, url: Optional[str] = None) -> Optional[FoundSource]:
        return None


def _key(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()


def same_title(a: str, b: str) -> bool:
    """Titles that name the same work (case, punctuation and a trailing subtitle aside)."""
    x, y = _key(a), _key(b)
    if not x or not y:
        return False
    if x == y:
        return True
    shorter, longer = sorted((x, y), key=len)
    return len(shorter.split()) >= 4 and longer.startswith(shorter)


class SemanticScholarLookup(CitationLookup):
    _FIELDS = "title,authors,year,venue,journal,externalIds,url"

    def __init__(self, base_url: str, timeout_seconds: float = 15.0, api_key: Optional[str] = None) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._headers = {"x-api-key": api_key} if api_key else {}  # without a key: the shared, often busy pool

    async def find(self, title: str, url: Optional[str] = None) -> Optional[FoundSource]:
        async with httpx.AsyncClient(timeout=self._timeout, headers=self._headers) as client:
            for attempt, candidate in enumerate(title_candidates(title)):
                if attempt:
                    await asyncio.sleep(1.0)  # a key allows one request per second
                data = await self._match(client, candidate)
                if data and same_title(data.get("title") or "", candidate):
                    return FoundSource(title=data["title"], details=_details(data), url=data.get("url") or url)
        return None

    async def _match(self, client: httpx.AsyncClient, query: str) -> Optional[dict]:
        try:
            response = await client.get(f"{self._base}/paper/search/match",
                                        params={"query": query, "fields": self._FIELDS})
            if response.status_code != 200:
                logger.info("Semantic Scholar found no match for %r (HTTP %s)", query, response.status_code)
                return None
            return (response.json().get("data") or [None])[0]
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Semantic Scholar lookup failed for %r: %s", query, exc)
            return None


_BRACKETED = re.compile(r"[【\[(（][^】\])）]{0,40}[】\])）]")
_SEPARATOR = re.compile(r"\s+[|·•–—-]\s+|\s*[|｜]\s*")


def title_candidates(title: str) -> list[str]:
    """The title as given, then the paper title inside a web page's title: tags like '【DAILY READING】' or
    '[PDF]' dropped and site names after ' | ' / ' - ' cut off (pieces of at least 4 words, longest first)."""
    title = title.strip()
    if not title:
        return []
    found = [title]
    cleaned = _BRACKETED.sub(" ", title).strip()
    pieces = sorted((p.strip(" .:") for p in _SEPARATOR.split(cleaned)), key=len, reverse=True)
    for piece in [cleaned, *pieces]:
        if len(piece.split()) >= 4 and _key(piece) not in {_key(f) for f in found}:
            found.append(piece)
    return found[:3]


def _details(paper: dict) -> str:
    authors = ", ".join(a.get("name", "") for a in paper.get("authors") or [] if a.get("name"))
    journal = paper.get("journal") or {}
    venue = journal.get("name") or paper.get("venue") or ""
    extra = ", ".join(x for x in (f"vol. {journal['volume']}" if journal.get("volume") else "",
                                  f"pp. {journal['pages'].strip()}" if journal.get("pages") else "") if x)
    doi = (paper.get("externalIds") or {}).get("DOI")
    parts = [f"Authors: {authors}" if authors else "", f"Title: {paper.get('title', '')}",
             f"Venue: {venue}" if venue else "", extra, f"Year: {paper['year']}" if paper.get("year") else "",
             f"DOI: {doi}" if doi else ""]
    return "; ".join(p for p in parts if p)
