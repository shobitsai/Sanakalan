"""
requirements.py — A paper's journal guidelines and its approved requirement sets
===================================================================================
Use cases behind the guidelines API. A guideline is read once, when it is
added: its text is extracted (pasted text, a web page or a PDF), the LLM
proposes rules, and only rules whose sentence occurs in the text are kept.
The Requirements stage of every later workflow run uses them.
"""

from __future__ import annotations

import logging
from pathlib import PurePath
from typing import Optional

from app.config import RequirementsSettings
from app.requirements.models import GuidelineDocument, GuidelineKind, RequirementSet
from app.requirements.parser import GuidelineParser, ground
from app.requirements.ports import RequirementsRepository
from app.requirements.sources import GuidelineSourceError, fetch_url, pdf_text
from app.services.errors import GuidelineNotFoundError, GuidelineParsingError, GuidelineUnreadableError
from app.services.sessions import SessionService

logger = logging.getLogger(__name__)

_TEXT_FILES = {".txt", ".md", ".markdown", ".text"}


class RequirementsService:
    def __init__(
        self,
        sessions: SessionService,
        repository: RequirementsRepository,
        parser: GuidelineParser,
        settings: RequirementsSettings,
    ) -> None:
        self._sessions = sessions
        self._repository = repository
        self._parser = parser
        self._settings = settings

    # ── guidelines ────────────────────────────────────────────

    async def guidelines(self, session_id: str) -> list[GuidelineDocument]:
        await self._sessions.get(session_id)
        return await self._repository.list_guidelines(session_id)

    async def add_text(self, session_id: str, text: str, label: Optional[str] = None) -> GuidelineDocument:
        await self._sessions.get(session_id)
        return await self._add(session_id, "text", (label or "").strip() or "Pasted guidelines", text)

    async def add_url(self, session_id: str, url: str) -> GuidelineDocument:
        await self._sessions.get(session_id)
        try:
            label, text = await fetch_url(url, self._settings.fetch_timeout_s, self._settings.fetch_max_bytes)
        except GuidelineSourceError as exc:
            raise GuidelineUnreadableError(str(exc)) from exc
        return await self._add(session_id, "url", label, text)

    async def add_file(self, session_id: str, filename: str, data: bytes) -> GuidelineDocument:
        await self._sessions.get(session_id)
        suffix = PurePath(filename).suffix.lower()
        if suffix == ".pdf" or data[:5] == b"%PDF-":
            try:
                text = pdf_text(data)
            except GuidelineSourceError as exc:
                raise GuidelineUnreadableError(str(exc)) from exc
            return await self._add(session_id, "pdf", filename, text)
        if suffix in _TEXT_FILES:
            return await self._add(session_id, "text", filename, data.decode("utf-8", errors="replace"))
        raise GuidelineUnreadableError("Add guidelines as a PDF or a text file, or paste them as text.")

    async def remove(self, session_id: str, guideline_id: str) -> None:
        await self._sessions.get(session_id)
        if not await self._repository.delete_guideline(session_id, guideline_id):
            raise GuidelineNotFoundError(guideline_id)

    # ── approved requirement sets ─────────────────────────────

    async def requirement_sets(self, session_id: str) -> list[RequirementSet]:
        """Every approved set of the paper, newest first."""
        await self._sessions.get(session_id)
        return list(reversed(await self._repository.list_requirement_sets(session_id)))

    # ── internals ─────────────────────────────────────────────

    async def _add(self, session_id: str, kind: GuidelineKind, label: str, text: str) -> GuidelineDocument:
        text = text.strip()
        if not text:
            raise GuidelineUnreadableError("The guidelines are empty.")
        if len(text) > self._settings.guideline_max_chars:
            raise GuidelineUnreadableError(
                f"The guidelines are longer than {self._settings.guideline_max_chars:,} characters — "
                "add only the formatting part.")
        try:
            extracted = await self._parser.extract(text)
        except Exception as exc:
            logger.warning("Guideline parsing failed", exc_info=True)
            raise GuidelineParsingError() from exc
        guideline = GuidelineDocument(session_id=session_id, kind=kind, label=label[:200], text=text)
        rules, notes = ground(extracted, text, "guideline", guideline.label, guideline.id)
        if not rules:
            notes.append("No formatting rule (page or word limits, abstract, keywords, layout, citations) was found.")
        guideline.rules, guideline.notes = rules, notes
        return await self._repository.add_guideline(guideline)
