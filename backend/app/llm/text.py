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
