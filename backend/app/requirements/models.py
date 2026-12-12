"""
models.py — Guidelines, the rules found in them, and approved requirement sets
=================================================================================
* `GuidelineDocument` — a journal's author guidelines the user added to a
  paper (pasted text, a web page or a PDF), with the rules found in it.
* `SourcedRule` — one rule with the exact sentence it came from, so the user
  can check it; rules without a source sentence are never used.
* `RequirementSet` — what one workflow run agreed to follow: the overrides
  on top of the journal profile, the rules they came from and how each
  conflict was resolved. Numbered per paper (v1, v2, ...) and immutable.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.requirements.settings import SettingName

GuidelineKind = Literal["text", "url", "pdf"]
RuleOrigin = Literal["guideline", "user"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


class ExtractedRule(BaseModel):
    """A rule as the extractor reads it (checked against the source before use)."""

    setting: SettingName
    value: str = Field(description="The value as the text states it, e.g. '250', '10 pages', 'yes', 'author-year'")
    quote: str = Field(description="The sentence of the text that states this rule, copied exactly")


class ExtractedRules(BaseModel):
    # the tool name models are asked to call; snake_case is what they tend to write anyway
    model_config = ConfigDict(title="extracted_rules")

    rules: list[ExtractedRule] = Field(default_factory=list)


class SourcedRule(BaseModel):
    """A checked rule: a valid value for an allowed setting, and the sentence that states it."""

    setting: str
    value: Any
    quote: str
    origin: RuleOrigin
    source: str = Field(description="Where it came from, as shown to the user (file name, web page, 'your requirements')")
    source_id: Optional[str] = None  # the guideline document, if any


class GuidelineDocument(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    kind: GuidelineKind
    label: str
    text: str
    rules: list[SourcedRule] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list, description="Rules that were found but not used, and why")
    created_at: datetime = Field(default_factory=_now)


class Resolution(BaseModel):
    """How one conflict was settled (kept so a later run can reuse the choice)."""

    key: str
    choice: str
    summary: str
    fingerprint: str  # what the conflict was about; the choice is reused only while it is unchanged


class RequirementSet(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    run_id: Optional[str] = None
    number: int = 0
    journal_id: str
    article_type: str
    overrides: dict[str, Any] = Field(default_factory=dict, description="Layered on the journal profile")
    rules: list[SourcedRule] = Field(default_factory=list, description="Rules from guidelines and the user")
    resolutions: list[Resolution] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list, description="Guideline documents that were read")
    summary: str = ""
    created_at: datetime = Field(default_factory=_now)

    def same_rules(self, other: "RequirementSet") -> bool:
        """Whether two sets ask for the same thing (then no new version is needed)."""
        def key(s: RequirementSet) -> Any:
            return (s.journal_id, s.article_type, s.overrides,
                    sorted((r.setting, repr(r.value), r.quote) for r in s.rules),
                    sorted((r.key, r.choice, r.fingerprint) for r in s.resolutions))
        return key(self) == key(other)
