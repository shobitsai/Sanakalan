"""
fetch.py — open a candidate source safely and return its full text.

Order: open-access PDF, the page itself, the page's citation_pdf_url; Tavily Extract as the
fallback. Only public http(s) hosts are fetched (search results must never reach the server's
own network), with a size and time limit from config.
"""

import ipaddress
import logging
import re
import socket
from typing import Optional
from urllib.parse import urljoin, urlparse

import fitz
import httpx
from bs4 import BeautifulSoup

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper
from plagiarism.search import web

logger = logging.getLogger(__name__)
settings = get_settings()

_UA = {"User-Agent": "Mozilla/5.0 (compatible; SankalanPlagiarismChecker/1.0; academic integrity check)"}


# ── Fetching ────────────────────────────────────────────────────────────


def _public_http_url(url: str) -> bool:
    """Only fetch public http(s) hosts: search results must not reach the server's own network."""
    try:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return False
        for info in socket.getaddrinfo(p.hostname, None):
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False
        return True
    except (OSError, ValueError):
        return False


def _get(url: str) -> Optional[httpx.Response]:
    if not _public_http_url(url):
        return None
    try:
        with httpx.Client(headers=_UA, timeout=httpx.Timeout(float(settings.FETCH_TIMEOUT_SECONDS), connect=10.0),
                          follow_redirects=True, max_redirects=5) as c:
            r = c.get(url)
        if r.status_code != 200 or len(r.content) > settings.FETCH_MAX_MB * 1024 * 1024:
            return None
        if not _public_http_url(str(r.url)):  # a redirect must not land on a private address
            return None
        return r
    except httpx.HTTPError:
        return None


def _pdf_to_text(data: bytes) -> Optional[str]:
    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            return "\n".join(p.get_text() for p in doc)
    except Exception:
        return None


def _html_to_text(html: str, base_url: str) -> tuple[str, Optional[str]]:
    soup = BeautifulSoup(html, "html.parser")
    meta_pdf = soup.find("meta", attrs={"name": "citation_pdf_url"})
    pdf_url = urljoin(base_url, meta_pdf["content"]) if meta_pdf and meta_pdf.get("content") else None
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
        tag.decompose()
    root = soup.find("article") or soup.find("main") or soup.body or soup
    return root.get_text("\n", strip=True), pdf_url


def _looks_pdf(r: httpx.Response) -> bool:
    return "pdf" in r.headers.get("content-type", "").lower() or r.content[:5] == b"%PDF-"


def fetch_full_text(c: CandidatePaper) -> Optional[str]:
    """Best available full text of a candidate, or None."""
    urls = []
    if c.pdf_url:
        urls.append(c.pdf_url)
    if c.url:
        m = re.match(r"https?://arxiv\.org/abs/([^?#]+)", c.url)
        urls.append(f"https://arxiv.org/pdf/{m.group(1)}" if m else c.url)
    for url in urls:
        r = _get(url)
        if r is None:
            continue
        if _looks_pdf(r):
            text = _pdf_to_text(r.content)
        else:
            text, meta_pdf = _html_to_text(r.text, str(r.url))
            if meta_pdf:  # academic landing pages point at their PDF
                r2 = _get(meta_pdf)
                if r2 is not None and _looks_pdf(r2):
                    text = _pdf_to_text(r2.content) or text
        if text and len(text.split()) > 150:
            return text
    # Our fetcher failed (blocked, JS-rendered page): let Tavily Extract try the page.
    for url in urls:
        if _public_http_url(url) and (text := web.extract(url)) and len(text.split()) > 150:
            return text
    return None
