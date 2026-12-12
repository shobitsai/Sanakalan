"""
text.py — Model-written text made safe to put into a paper
=============================================================
Models like to write typographic characters the author never used:
non-breaking hyphens (U+2011, which pdflatex refuses: "Unicode character not
set up for use with LaTeX"), no-break or narrow spaces, zero-width spaces.
They are replaced with their plain forms — unless the original text already
used them (then they are the author's choice).
"""

from __future__ import annotations

import ast
import re

_PLAIN = {
    "‐": "-",  # hyphen
    "‑": "-",  # non-breaking hyphen
    "‒": "-",  # figure dash
    " ": " ",  # no-break space
    " ": " ",  # narrow no-break space
    " ": " ",  # figure space
    " ": " ",  # thin space
    "​": "",   # zero-width space
    "﻿": "",   # zero-width no-break space
}


def plain_typography(text: str, original: str = "") -> str:
    """`text` with the characters above made plain, except those `original` already contains."""
    table = {ord(c): r for c, r in _PLAIN.items() if c not in original}
    return text.translate(table)


_BLOCKS = re.compile(r"\[\s*\{\s*'type'\s*:\s*'text'.*?\}\s*\]", re.S)


def unwrap_content_blocks(text: str) -> str:
    """Text that a model's reply-as-a-list leaked into (``[{'type': 'text', 'text': '…', 'extras': …}]``),
    with each such list replaced by the text it carries. Text without one is returned unchanged."""
    def text_of(match: re.Match[str]) -> str:
        try:
            blocks = ast.literal_eval(match.group(0))
        except (ValueError, SyntaxError):
            return match.group(0)
        if not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
            return match.group(0)
        return "".join(str(b.get("text", "")) for b in blocks if b.get("type") == "text")
    return _BLOCKS.sub(text_of, text) if "'type'" in text else text
