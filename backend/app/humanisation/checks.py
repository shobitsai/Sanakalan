"""
checks.py — Deterministic checks on a rewritten paragraph
============================================================
    numbers_changed   every number of the original, exactly as often (citations
                      and LaTeX are locked by protect.py and checked there)
    length_problem    the rewrite stays close to the original length
    reading_ease      Flesch reading ease (English) — information for the user,
                      not a gate: higher is easier to read
    skip_reason       why a paragraph is not offered for rewriting at all
                      (too short, a table or caption, mostly locked content)
"""

from __future__ import annotations

import re
from collections import Counter
from difflib import SequenceMatcher
from typing import Optional

from app.humanisation.protect import TOKEN

_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_WORD = re.compile(r"[A-Za-z][A-Za-z'’-]*")
_SENTENCE_END = re.compile(r"[.!?]+(?:\s|$)")
_CAPTION = re.compile(r"^\s*(table|fig\.?|figure|algorithm|listing)\s*[\dIVX]+[.:]", re.I)


def numbers(text: str) -> Counter[str]:
    """The numbers in a text (outside tokens), e.g. '4.1', '1,000', '2023'."""
    return Counter(n.replace(",", "") for n in _NUMBER.findall(TOKEN.sub(" ", text)))


def numbers_changed(before: str, after: str) -> Optional[str]:
    """What happened to the numbers, or None when every number is still there exactly as often."""
    old, new = numbers(before), numbers(after)
    lost, added = sorted((old - new).elements()), sorted((new - old).elements())
    if not lost and not added:
        return None
    parts = ([f"lost {', '.join(lost)}"] if lost else []) + ([f"added {', '.join(added)}"] if added else [])
    return "numbers changed: " + "; ".join(parts)


def words(text: str) -> int:
    return len(TOKEN.sub(" token ", text).split())


def word_change(before: str, after: str) -> float:
    """Share of words changed between two texts (0 = identical, 1 = nothing in common)."""
    return 1 - SequenceMatcher(None, before.split(), after.split(), autojunk=False).ratio()


def length_problem(before: str, after: str, low: float, high: float) -> Optional[str]:
    ratio = words(after) / max(words(before), 1)
    if ratio < low:
        return f"too short ({ratio:.0%} of the original length)"
    if ratio > high:
        return f"too long ({ratio:.0%} of the original length)"
    return None


def _syllables(word: str) -> int:
    word = word.casefold().strip("'’-")
    groups = re.findall(r"[aeiouy]+", word)
    count = len(groups) - (1 if word.endswith("e") and len(groups) > 1 and not word.endswith("le") else 0)
    return max(count, 1)


def reading_ease(text: str) -> Optional[float]:
    """Flesch reading ease (about 0–100; academic prose is often 10–40). None for very short texts."""
    plain = TOKEN.sub(" ", text)
    found = _WORD.findall(plain)
    sentences = max(len(_SENTENCE_END.findall(plain)), 1)
    if len(found) < 20:
        return None
    syllables = sum(_syllables(w) for w in found)
    return round(206.835 - 1.015 * len(found) / sentences - 84.6 * syllables / len(found), 1)


def skip_reason(paragraph: str, prose: str, min_words: int) -> Optional[str]:
    """Why a paragraph is left alone (None = it can be rewritten). `prose` is the paragraph without locked spans."""
    lines = [line for line in paragraph.splitlines() if line.strip()]
    if _CAPTION.match(paragraph) or sum(line.count("|") >= 2 for line in lines) >= 2:
        return "a table or caption"
    if len(_WORD.findall(prose)) < min_words:
        return "too short to gain from a rewrite"
    if len(prose.strip()) < 0.5 * len(paragraph.strip()):
        return "mostly LaTeX, math or citations"
    return None
