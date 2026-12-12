"""
citations.py — The bibliography entry of a source the author chose to cite
==============================================================================
For a plagiarism finding answered "cite", the Revision Agent needs the
source's details to add it to the reference list. `CitationLookup` finds
them by the source's title; the Semantic Scholar adapter accepts a match
only when its title is the one asked for (a wrong reference is worse than
none — the edit then says the entry was built from the title alone).
"""

from __future__ import annotations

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

    def __init__(self, base_url: str, timeout_seconds: float = 15.0) -> None:
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds

    async def find(self, title: str, url: Optional[str] = None) -> Optional[FoundSource]:
        if not title.strip():
            return None
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                response = await client.get(f"{self._base}/paper/search/match",
                                            params={"query": title, "fields": self._FIELDS})
            if response.status_code != 200:
                logger.info("Semantic Scholar found no match for %r (HTTP %s)", title, response.status_code)
                return None
            data = (response.json().get("data") or [None])[0]
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Semantic Scholar lookup failed for %r: %s", title, exc)
            return None
        if not data or not same_title(data.get("title") or "", title):
            return None
        return FoundSource(title=data["title"], details=_details(data), url=data.get("url") or url)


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
