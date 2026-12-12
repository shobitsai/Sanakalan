"""
sources.py — Guideline text from a web page or a PDF
=======================================================
* web pages: fetched over http(s) from public addresses only (a link the
  user pastes must not reach services on the local network), size-capped,
  HTML reduced to its readable text;
* PDFs: text of every page (PyMuPDF).
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx


class GuidelineSourceError(Exception):
    """The guideline could not be read (bad link, unreachable page, empty or unreadable file)."""


# ── PDF ───────────────────────────────────────────────────────

def pdf_text(data: bytes) -> str:
    import fitz  # PyMuPDF

    try:
        with fitz.open(stream=data, filetype="pdf") as document:
            text = "\n\n".join(page.get_text() for page in document)
    except Exception as exc:
        raise GuidelineSourceError("The file is not a readable PDF.") from exc
    if not text.strip():
        raise GuidelineSourceError("The PDF has no text (is it a scan?). Paste the guidelines as text instead.")
    return text


# ── HTML ──────────────────────────────────────────────────────

_SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer", "form", "template"}
_BLOCK = {"p", "div", "li", "ul", "ol", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6",
          "table", "tr", "br", "dt", "dd", "blockquote", "pre", "main"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skipping = 0
        self._in_title = False

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP:
            self._skipping += 1
        elif tag == "title":
            self._in_title = True
        elif tag in _BLOCK:
            self.parts.append("\n\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP and self._skipping:
            self._skipping -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in _BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title += data
        elif not self._skipping:
            self.parts.append(data)


def html_text(html: str) -> tuple[str, str]:
    """(page title, readable text) of an HTML page."""
    parser = _TextExtractor()
    parser.feed(html)
    text = re.sub(r"[ \t\r\f\v\xa0]+", " ", "".join(parser.parts))
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return re.sub(r"\s+", " ", parser.title).strip(), text


# ── web pages ─────────────────────────────────────────────────

def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        address = ipaddress.ip_address(info[4][0].split("%")[0])
        if not address.is_global:
            return False
    return True


async def _check_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise GuidelineSourceError("Use a full web address that starts with http:// or https://.")
    if not await asyncio.to_thread(_public_host, parsed.hostname):
        raise GuidelineSourceError("That address is not a public web page.")


async def fetch_url(url: str, timeout_s: float, max_bytes: int, max_redirects: int = 5) -> tuple[str, str]:
    """(label, text) of a public web page or PDF."""
    url = url.strip()
    async with httpx.AsyncClient(timeout=timeout_s, follow_redirects=False,
                                 headers={"User-Agent": "Sankalan guideline reader"}) as client:
        for _ in range(max_redirects + 1):
            await _check_url(url)  # every hop: a redirect must not lead to a private address
            try:
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        url = urljoin(url, response.headers.get("location", ""))
                        continue
                    if response.status_code >= 400:
                        raise GuidelineSourceError(f"The page answered with HTTP {response.status_code}.")
                    data = await _read_capped(response, max_bytes)
                    content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                    encoding: Optional[str] = response.encoding
            except httpx.HTTPError as exc:
                raise GuidelineSourceError(f"The page could not be fetched ({type(exc).__name__}).") from exc
            return _page_text(url, data, content_type, encoding)
    raise GuidelineSourceError("The page redirects too many times.")


async def _read_capped(response: httpx.Response, max_bytes: int) -> bytes:
    data = bytearray()
    async for chunk in response.aiter_bytes():
        data.extend(chunk)
        if len(data) > max_bytes:
            raise GuidelineSourceError(f"The page is larger than {max_bytes // 1_000_000} MB.")
    return bytes(data)


def _page_text(url: str, data: bytes, content_type: str, encoding: Optional[str]) -> tuple[str, str]:
    label = urlparse(url).netloc + urlparse(url).path
    if content_type == "application/pdf" or data[:5] == b"%PDF-":
        return label, pdf_text(data)
    decoded = data.decode(encoding or "utf-8", errors="replace")
    if "html" in content_type or "<html" in decoded[:2000].lower():
        title, text = html_text(decoded)
        label = title or label
    else:
        text = decoded
    if not text.strip():
        raise GuidelineSourceError("The page has no readable text.")
    return label, text
