"""Humanisation (Phase 6): what the style model answers, and the proposal the user reviews."""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


# ── what the style model answers ──────────────────────────────

class RewrittenParagraph(BaseModel):
    number: int = Field(description="The paragraph number as given")
    text: str = Field(description="The rewritten paragraph, every [[Tn]] token kept exactly once")


class StyleRewrite(BaseModel):
    model_config = ConfigDict(title="style_rewrite")

    paragraphs: list[RewrittenParagraph] = Field(default_factory=list)


# ── what the user reviews ─────────────────────────────────────

class ParagraphChange(BaseModel):
    number: int  # 1-based paragraph of the part
    before: str
    after: str  # == before when the original is kept
    kept: str = ""  # why the original is kept (checks failed twice, model error, ...)
    similarity: Optional[float] = None  # meaning similarity of the rewrite (None: not measured)
    attempts: int = 0
    ease_before: Optional[float] = None
    ease_after: Optional[float] = None

    @property
    def changed(self) -> bool:
        return not self.kept and self.after.strip() != self.before.strip()


class PartChange(BaseModel):
    part: str  # "abstract" or "section:<index>"
    label: str  # the part as the user knows it
    paragraphs: list[ParagraphChange] = Field(default_factory=list)
    skipped: list[str] = Field(default_factory=list)  # "¶3: a table or caption"

    def changed(self) -> list[ParagraphChange]:
        return [p for p in self.paragraphs if p.changed]

    def text(self, original: str, rewritten: bool) -> str:
        """The part's paragraphs joined, before or after the accepted rewrites (for the diff)."""
        from app.agent.content_parts import paragraph_texts

        by_number = {p.number: p.after for p in self.changed()} if rewritten else {}
        return "\n\n".join(by_number.get(n, p) for n, p in enumerate(paragraph_texts(original), start=1))


class HumanisationProposal(BaseModel):
    parts: list[PartChange] = Field(default_factory=list)
    unavailable: str = ""  # why nothing could be proposed (model off, no key, ...)
    input_tokens: int = 0
    output_tokens: int = 0

    def changed_parts(self) -> list[PartChange]:
        return [p for p in self.parts if p.changed()]
