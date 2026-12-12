"""
settings.py — The rules a requirement can set
================================================
One allow-list shared by everything that changes the journal's rules: a
journal's guideline document, the author's own requirements, and the
Formatting Agent's chat instructions. Each setting knows where it lives in
`JournalRequirements`, how to read a value written in words, and how to
describe a value back to the user.

Adding a setting here makes it available to all three.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Literal, Optional

from app.journals.models import JournalRequirements

_NONE_WORDS = {"none", "no limit", "unlimited", "null", "no", "n/a", "not required"}


def parse_bool(raw: str) -> bool:
    value = raw.strip().casefold()
    if value in {"true", "yes", "on", "1", "enable", "enabled", "required"}:
        return True
    if value in {"false", "no", "off", "0", "disable", "disabled", "not required", "optional"}:
        return False
    raise ValueError(f"'{raw}' is not yes/no")


def parse_choice(*allowed: Any, aliases: Optional[dict[str, Any]] = None) -> Callable[[str], Any]:
    """One of `allowed` (case-insensitive); `aliases` maps other common wordings to one of them."""
    def parse(raw: str) -> Any:
        text = raw.strip().casefold()
        for option in allowed:
            if str(option).casefold() == text:
                return option
        if aliases and text in aliases:
            return aliases[text]
        raise ValueError(f"'{raw}' is not one of {', '.join(map(str, allowed))}")
    return parse


def parse_number(kind: type, nullable: bool = False) -> Callable[[str], Any]:
    """'250', '250 words', '1.5' → a number; 'no limit' → None where the rule may be unset."""
    def parse(raw: str) -> Any:
        text = raw.strip().casefold()
        if nullable and text in _NONE_WORDS:
            return None
        match = re.search(r"\d+(?:\.\d+)?", text)
        if not match:
            raise ValueError(f"'{raw}' is not a number")
        number = float(match.group())
        if kind is int:
            if number != int(number):
                raise ValueError(f"'{raw}' is not a whole number")
            if number <= 0:
                raise ValueError(f"'{raw}' must be greater than zero")
            return int(number)
        return number
    return parse


@dataclass(frozen=True)
class Setting:
    path: tuple[str, ...]  # where it lives in JournalRequirements, e.g. ('limits', 'max_pages')
    label: str
    parse: Callable[[str], Any]
    unit: str = ""
    question: str = ""  # how to ask which value to follow, when "Which <label> ...?" reads badly

    def current(self, requirements: JournalRequirements) -> Any:
        value: Any = requirements
        for part in self.path:
            value = getattr(value, part)
        return value

    def override(self, value: Any) -> dict[str, Any]:
        """A requirements overlay (merged like a profile layer) that sets this value."""
        overlay: dict[str, Any] = {self.path[-1]: value}
        for part in reversed(self.path[:-1]):
            overlay = {part: overlay}
        return overlay

    def ask(self) -> str:
        return self.question or f"Which {self.label} should the paper follow?"

    def describe(self, value: Any) -> str:
        if value is None:
            return "no limit" if self.unit else "not set"
        if isinstance(value, bool):
            return "yes" if value else "no"
        return f"{value} {self.unit}".strip()


SETTINGS: dict[str, Setting] = {
    # layout and submission (also what chat instructions used to be limited to)
    "columns": Setting(("layout", "columns"), "number of columns", parse_choice(1, 2)),
    "font_size_pt": Setting(("layout", "font_size_pt"), "body font size", parse_number(int), "pt"),
    "line_spacing": Setting(("layout", "line_spacing"), "line spacing", parse_number(float)),
    "paper": Setting(("layout", "paper"), "paper size", parse_choice("a4", "letter")),
    "double_blind": Setting(("submission", "double_blind"), "anonymous (double-blind) submission", parse_bool,
                            question="Should the submission be anonymous (double-blind)?"),
    "line_numbers": Setting(("submission", "line_numbers"), "line numbers", parse_bool,
                            question="Should the paper have line numbers?"),
    # length limits
    "max_pages": Setting(("limits", "max_pages"), "page limit", parse_number(int, nullable=True), "pages"),
    "max_words": Setting(("limits", "max_words"), "word limit", parse_number(int, nullable=True), "words"),
    "max_figures": Setting(("limits", "max_figures"), "figure limit", parse_number(int, nullable=True), "figures"),
    "max_tables": Setting(("limits", "max_tables"), "table limit", parse_number(int, nullable=True), "tables"),
    "max_references": Setting(("limits", "max_references"), "reference limit",
                              parse_number(int, nullable=True), "references"),
    # front matter
    "title_max_words": Setting(("front_matter", "title_max_words"), "title length limit",
                               parse_number(int, nullable=True), "words"),
    "abstract_max_words": Setting(("front_matter", "abstract", "max_words"), "abstract word limit",
                                  parse_number(int, nullable=True), "words"),
    "abstract_min_words": Setting(("front_matter", "abstract", "min_words"), "minimum abstract length",
                                  parse_number(int, nullable=True), "words"),
    "keywords_required": Setting(("front_matter", "keywords", "required"), "keywords required", parse_bool,
                                 question="Should the paper have keywords?"),
    "keywords_min": Setting(("front_matter", "keywords", "min_count"), "minimum number of keywords",
                            parse_number(int, nullable=True), "keywords"),
    "keywords_max": Setting(("front_matter", "keywords", "max_count"), "maximum number of keywords",
                            parse_number(int, nullable=True), "keywords"),
    # citations
    "citation_style": Setting(("citations", "style"), "citation style", parse_choice(
        "numeric", "author-year", aliases={
            "numbered": "numeric", "number": "numeric", "numerical": "numeric", "ieee": "numeric",
            "vancouver": "numeric", "author-date": "author-year", "author year": "author-year",
            "name-year": "author-year", "harvard": "author-year", "apa": "author-year"})),
}

SettingName = Literal[
    "columns", "font_size_pt", "line_spacing", "paper", "double_blind", "line_numbers",
    "max_pages", "max_words", "max_figures", "max_tables", "max_references",
    "title_max_words", "abstract_max_words", "abstract_min_words",
    "keywords_required", "keywords_min", "keywords_max", "citation_style",
]
