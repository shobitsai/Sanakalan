"""
protect.py — De-TeX / Re-TeX: lock what a style rewrite must not touch
=========================================================================
Before a paragraph is rewritten, everything that is not plain prose is
swapped for a numbered token: LaTeX environments and math, LaTeX commands
(with their arguments), citation markers like [3] or [2–4], [TODO: ...]
placeholders, URLs and DOIs. The model rewrites prose around the tokens;
afterwards each token is put back.

    protected = protect(paragraph)          # "As shown in [[T1]], we ..."
    restored = restore(rewritten, protected) # TokenError if any token is
                                             # missing, duplicated or unknown

Tokens may move within the paragraph (a clause can be reordered), but every
one must appear exactly once — deterministic, no model judgement involved.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

TOKEN = re.compile(r"\[\[T(\d+)\]\]")
_TOKEN_LIKE = re.compile(r"\[\[\s*T\s*\d+\s*\]\]|\[\[|\]\]")

# order matters: larger constructs first, so their inner parts are not split
_LOCKED = [
    re.compile(r"\\begin\{([^}]+)\}.*?\\end\{\1\}", re.S),  # environments (equations, tables, lists, ...)
    re.compile(r"\$\$.*?\$\$", re.S),                        # display math
    re.compile(r"\\\[.*?\\\]", re.S),
    re.compile(r"\\\(.*?\\\)", re.S),                        # inline math
    re.compile(r"(?<!\\)\$(?:\\.|[^$\\])+?\$"),
    # a command with its optional and braced arguments (one level of nesting inside braces)
    re.compile(r"\\[A-Za-z@]+\*?(?:\s*\[[^\]]*\])*(?:\s*\{(?:[^{}]|\{[^{}]*\})*\})*"),
    re.compile(r"\\[^A-Za-z\s]"),                             # escaped characters: \% \& \_ ...
    re.compile(r"\[TODO[^\]]*\]", re.I),                      # placeholders the author fills in
    re.compile(r"\[\d+(?:\s*[-–,]\s*\d+)*\]"),                # numbered citations [1], [2, 3], [4–6]
    re.compile(r"https?://\S+|doi:\s*\S+|\b10\.\d{4,9}/\S+", re.I),  # URLs and DOIs
]


class TokenError(ValueError):
    """The rewrite lost, duplicated or invented a locked token."""


@dataclass
class Protected:
    text: str  # the paragraph with tokens in place of the locked spans
    spans: list[str] = field(default_factory=list)  # spans[i] is token T(i+1)

    @property
    def prose_only(self) -> str:
        return TOKEN.sub(" ", self.text)


def protect(paragraph: str) -> Protected:
    """The paragraph with every locked span replaced by [[Tn]] (n from 1, in order of appearance)."""
    if _TOKEN_LIKE.search(paragraph):
        raise TokenError("the text already contains '[[' or ']]', which tokens use")
    taken: list[tuple[int, int]] = []
    for pattern in _LOCKED:
        for match in pattern.finditer(paragraph):
            start, end = match.span()
            if start == end or any(start < e and s < end for s, e in taken):
                continue
            taken.append((start, end))
    taken.sort()
    out, spans, last = [], [], 0
    for start, end in taken:
        spans.append(paragraph[start:end])
        out.append(paragraph[last:start] + f"[[T{len(spans)}]]")
        last = end
    out.append(paragraph[last:])
    return Protected("".join(out), spans)


def restore(rewritten: str, protected: Protected) -> str:
    """The rewritten paragraph with every token put back; TokenError when the tokens don't match exactly."""
    found = [int(n) for n in TOKEN.findall(rewritten)]
    expected = range(1, len(protected.spans) + 1)
    missing = [n for n in expected if n not in found]
    repeated = sorted({n for n in found if found.count(n) > 1})
    unknown = sorted({n for n in found if n not in expected})
    stray = _TOKEN_LIKE.findall(TOKEN.sub("", rewritten))
    problems = [f"{label} {', '.join(_shown(protected, n) for n in ns)}" for label, ns in (
        ("lost", missing), ("repeated", repeated), ("invented", unknown)) if ns]
    if stray:
        problems.append("left broken token marks")
    if problems:
        raise TokenError("; ".join(problems))
    return TOKEN.sub(lambda m: protected.spans[int(m.group(1)) - 1], rewritten)


def _shown(protected: Protected, n: int) -> str:
    if 1 <= n <= len(protected.spans):
        span = " ".join(protected.spans[n - 1].split())
        return span if len(span) <= 40 else span[:39] + "…"
    return f"[[T{n}]]"
