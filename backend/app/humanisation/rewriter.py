"""
rewriter.py — The style model: rewrites a section's paragraphs for readability
=================================================================================
One call per section (all its eligible paragraphs at once, to keep the number
of requests low); a second call only for the paragraphs whose first rewrite
failed a check, with what went wrong.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod

from langchain_core.messages import HumanMessage, SystemMessage

from app.humanisation.models import StyleRewrite
from app.llm import AbstractLLMProvider
from app.llm.structured import Usage, ask_structured
from app.llm.text import plain_typography

_STYLE = """You copy-edit paragraphs of a research paper for readability. The author asked for clearer prose,
not for different content.

Make the text easier to read:
- split long sentences, prefer the active voice where the paper's own style allows, cut filler and empty
  phrases ("it is worth noting that", "in order to"), avoid needless nominalisations, keep related words together
- keep the author's voice, tense, terminology and level of formality; do not add hype or casual language
- keep the paper's punctuation and spelling conventions (no em dashes, semicolons or special characters
  the paper does not already use; British or American spelling as the paper has it)
- change only what makes reading easier: no synonym swaps for their own sake

Never change what the text says:
- keep every claim, its strength and its hedging ("may", "suggests"); add no claim, example, explanation or
  detail, and drop none
- keep every number exactly as written (no rounding, no "two" → "2")
- keep each [[Tn]] token exactly once, unchanged — they stand for citations, math, LaTeX and placeholders;
  you may move a token only together with the words it belongs to
- keep technical terms, names and abbreviations as they are; write in the paper's language
- keep about the same length; a paragraph that already reads well may be returned unchanged

Answer with every paragraph number you were given and its rewritten text (one paragraph each, no line breaks)."""


class StyleRewriter(ABC):
    @abstractmethod
    async def rewrite(self, label: str, paragraphs: dict[int, str], feedback: dict[int, str],
                      content_format: str) -> tuple[dict[int, str], Usage]:
        """Rewritten text by paragraph number (paragraphs it did not return are missing from the result)."""


class LLMStyleRewriter(StyleRewriter):
    def __init__(self, provider: AbstractLLMProvider) -> None:
        self._model = provider.get_chat_model()

    async def rewrite(self, label: str, paragraphs: dict[int, str], feedback: dict[int, str],
                      content_format: str) -> tuple[dict[int, str], Usage]:
        listed = [{"number": n, "text": text, **({"previous_attempt_failed_because": feedback[n]}
                                                  if n in feedback else {})} for n, text in paragraphs.items()]
        body = (f"PARAGRAPHS OF {label.upper()} ({'LaTeX source' if content_format == 'latex' else 'plain text'})\n"
                f"{json.dumps(listed, ensure_ascii=False, indent=1)}")
        answer, used = await ask_structured(self._model, StyleRewrite,
                                            [SystemMessage(content=_STYLE), HumanMessage(content=body)])
        return ({p.number: plain_typography(p.text, paragraphs[p.number]) for p in answer.paragraphs
                 if p.number in paragraphs}, used)
