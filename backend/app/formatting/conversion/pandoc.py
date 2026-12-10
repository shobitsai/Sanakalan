"""pandoc.py — DOCX conversion with pandoc (local binary or the compiler service)."""

from __future__ import annotations

import base64
import tempfile
from pathlib import Path
from typing import Optional

import httpx

from app.formatting.conversion.base import DocumentConverter
from app.formatting.errors import ConversionError
from app.formatting.process import run_process

CONVERT_DOCX_PATH = "/convert/docx"  # contract of latex-compiler/main.py


class LocalPandocConverter(DocumentConverter):
    def __init__(self, pandoc_path: str, timeout_seconds: int) -> None:
        self._pandoc = pandoc_path
        self._timeout = timeout_seconds

    async def to_docx(self, latex_source: str) -> bytes:
        with tempfile.TemporaryDirectory() as tmpdir:
            Path(tmpdir, "paper.tex").write_text(latex_source, encoding="utf-8")
            try:
                process = await run_process(
                    [self._pandoc, "paper.tex", "--from=latex", "--to=docx", "--output=paper.docx"],
                    cwd=tmpdir, timeout=self._timeout,
                )
            except FileNotFoundError as exc:
                raise ConversionError(f"pandoc not found at '{self._pandoc}'") from exc
            except TimeoutError as exc:
                raise ConversionError("DOCX conversion timed out") from exc
            docx = Path(tmpdir, "paper.docx")
            if process.returncode != 0 or not docx.exists():
                raise ConversionError(f"pandoc failed: {process.output[:500]}")
            return docx.read_bytes()


class RemotePandocConverter(DocumentConverter):
    def __init__(
        self,
        service_url: str,
        timeout_seconds: int,
        transport: Optional[httpx.AsyncBaseTransport] = None,  # injectable for tests
    ) -> None:
        self._url = service_url.rstrip("/") + CONVERT_DOCX_PATH
        self._timeout = timeout_seconds
        self._transport = transport

    async def to_docx(self, latex_source: str) -> bytes:
        try:
            async with httpx.AsyncClient(timeout=self._timeout + 10, transport=self._transport) as client:
                response = await client.post(
                    self._url, json={"latex_source": latex_source, "timeout_seconds": self._timeout}
                )
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise ConversionError(f"Conversion service at {self._url} is unreachable: {exc}") from exc
        data = response.json()
        if not data.get("success") or not data.get("docx_base64"):
            raise ConversionError(f"pandoc failed: {data.get('log_output', '')[:500]}")
        return base64.b64decode(data["docx_base64"])
