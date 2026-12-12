"""
parser.py — Reading rules out of a journal's guidelines
=========================================================
The LLM only PROPOSES rules: for an allowed setting, the value and the
sentence that states it. `ground` then keeps a rule only if

* the setting is on the allow-list and its value parses, and
* the quoted sentence really occurs in the text (so every rule the user is
  asked to confirm can be traced to its source — nothing is invented).

Long guidelines are read in chunks; rules from all chunks are combined.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from abc import ABC, abstractmethod
from typing import Optional

from langchain_core.messages import HumanMessage, SystemMessage

from app.llm import AbstractLLMProvider
from app.requirements.models import ExtractedRule, ExtractedRules, RuleOrigin, SourcedRule
from app.requirements.settings import SETTINGS

logger = logging.getLogger(__name__)


class GuidelineParser(ABC):
    @abstractmethod
    async def extract(self, text: str) -> list[ExtractedRule]:
        """Rules the text states, each with the sentence it comes from."""


_SYSTEM = """You read either a journal's author guidelines or an author's own requirements for their paper,
and list the formatting rules they state or ask for, for these settings only:
{settings}

For every rule:
- `setting`: one of the names above.
- `value`: the value as stated: a number ('250', '10'), 'yes'/'no', 'a4'/'letter', 'numeric'/'author-year',
  or 'no limit' when the text explicitly says there is none.
- `quote`: the sentence (or clause) that states the rule, copied EXACTLY from the text, at most 300 characters.

A request is a rule too: "Please keep my paper to at most 12 pages" → max_pages = 12;
"I need line numbers" → line_numbers = yes.

Only rules the text states or asks for explicitly. Never guess, never use outside knowledge of the journal,
and skip recommendations about content or style that are not one of the settings. If the text states
nothing for these settings, return an empty list."""


def chunks(text: str, size: int, limit: int) -> list[str]:
    """Split at paragraph breaks into pieces of at most ~`size` characters (at most `limit` pieces)."""
    pieces, current = [], ""
    for paragraph in re.split(r"\n\s*\n", text):
        while len(paragraph) > size:  # one very long paragraph
            pieces.append(paragraph[:size])
            paragraph = paragraph[size:]
        if current and len(current) + len(paragraph) + 2 > size:
            pieces.append(current)
            current = ""
        current = f"{current}\n\n{paragraph}" if current else paragraph
    if current.strip():
        pieces.append(current)
    return [p for p in pieces if p.strip()][:limit]


class LLMGuidelineParser(GuidelineParser):
    def __init__(self, llm_provider: AbstractLLMProvider, chunk_chars: int, max_chunks: int) -> None:
        self._llm = llm_provider.get_chat_model().with_structured_output(ExtractedRules)
        self._chunk_chars = chunk_chars
        self._max_chunks = max_chunks

    async def extract(self, text: str) -> list[ExtractedRule]:
        settings = "\n".join(f"- {name}: {s.label}" for name, s in SETTINGS.items())
        system = SystemMessage(content=_SYSTEM.format(settings=settings))
        found: list[ExtractedRule] = []
        pieces = chunks(text, self._chunk_chars, self._max_chunks)
        unread = 0
        for piece in pieces:
            result = await self._read([system, HumanMessage(content=piece)])
            if result is None:  # one unreadable answer must not lose the other pieces
                unread += 1
                continue
            found.extend(result.rules)
        if pieces and unread == len(pieces):
            raise GuidelineReadError("The model's answers could not be read")
        return found

    async def _read(self, messages: list) -> Optional[ExtractedRules]:
        """The model's rules for one piece; retried once when its structured answer is malformed."""
        for _ in range(2):
            try:
                return ExtractedRules.model_validate(await self._llm.ainvoke(messages))
            except Exception as exc:
                if not _is_malformed_output(exc):
                    raise
                recovered = _recover(exc)
                if recovered is not None:
                    return recovered
                logger.warning("The model's answer for a guideline piece was not valid", exc_info=True)
        return None


class GuidelineReadError(Exception):
    """No part of the guideline could be read by the model."""


def _recover(exc: Exception) -> Optional[ExtractedRules]:
    """Rules from a structured answer the provider rejected only for its form (e.g. Groq: wrong tool name)."""
    body = getattr(exc, "body", None)
    generation = body.get("error", {}).get("failed_generation") if isinstance(body, dict) else None
    if not isinstance(generation, str):
        return None
    try:
        data = json.loads(generation)
        data = data.get("arguments", data) if isinstance(data, dict) else data
        data = json.loads(data) if isinstance(data, str) else data
        return ExtractedRules.model_validate({"rules": data} if isinstance(data, list) else data)
    except (ValueError, TypeError, AttributeError):
        return None


def _is_malformed_output(exc: Exception) -> bool:
    text = str(exc)
    return ("tool_use_failed" in text or "output_parse_failed" in text or "Failed to parse tool call" in text
            or type(exc).__name__ in {
        "OutputParserException", "ValidationError"})


# ── grounding ─────────────────────────────────────────────────

def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    text = text.replace("“", '"').replace("”", '"').replace("’", "'").replace("‘", "'")
    text = re.sub(r"[‐-―]", "-", text)  # dashes
    return re.sub(r"\s+", " ", text).strip()


def _letters(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", "", _normalise(text))


def quoted_in(quote: str, text: str) -> bool:
    """The quote occurs in the text (ignoring case, spacing, quote marks and punctuation)."""
    if len(_normalise(quote).split()) < 3 or len(_letters(quote)) < 10:  # too short to identify a sentence
        return False
    return _normalise(quote) in _normalise(text) or _letters(quote) in _letters(text)


def ground(
    rules: list[ExtractedRule],
    text: str,
    origin: RuleOrigin,
    source: str,
    source_id: Optional[str] = None,
) -> tuple[list[SourcedRule], list[str]]:
    """Keep the rules that are allowed, valid and quoted from `text`; notes say why others were dropped."""
    kept: list[SourcedRule] = []
    notes: list[str] = []
    seen: set[tuple[str, str]] = set()
    for rule in rules:
        setting = SETTINGS.get(rule.setting)
        if setting is None:
            continue
        try:
            value = setting.parse(rule.value)
        except ValueError as exc:
            notes.append(f"Ignored a {setting.label} rule: {exc}.")
            continue
        if not quoted_in(rule.quote, text):
            notes.append(f"Ignored a {setting.label} rule ({setting.describe(value)}): "
                         "its sentence could not be found in the text.")
            continue
        if (rule.setting, repr(value)) in seen:
            continue
        seen.add((rule.setting, repr(value)))
        kept.append(SourcedRule(setting=rule.setting, value=value, quote=rule.quote.strip(), origin=origin,
                                source=source, source_id=source_id))
    return kept, notes
