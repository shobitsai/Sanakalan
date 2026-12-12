"""
models.py — What the Revision Agent proposes and what the user accepts
=========================================================================
The planner (an LLM) answers with a `RevisionPlanAnswer`: targeted edits, each
linked to the council issues it addresses, and the issues text editing cannot
fix (new experiments, data the author must supply). Every edit is drafted
once into a `ProposedEdit` — the exact before/after the user reviews (HITL-4).
Accepting an edit applies that text, not a new LLM call.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.agent.instructions import ContentOperation

# "{{CITE}}" in a cite edit's text: the marker of the reference it adds ([n] or \cite{key}), known once applied
CITE_TOKEN = "{{CITE}}"


# ── the planner's answer ──────────────────────────────────────

class PlannedEdit(BaseModel):
    issue_ids: list[str] = Field(description="Ids of the council issues this edit addresses, e.g. ['I1', 'I4']")
    op: Literal["rewrite", "add_paragraph", "add_section"]
    part: str = Field(description=(
        "Outline id. rewrite: the part to change ('abstract', 'section:3'); add_paragraph: the section to put it "
        "in; add_section: the section the new one goes after"))
    paragraph: Optional[int] = Field(default=None, description=(
        "rewrite: the one paragraph (1-based) to change, or null for the whole part; add_paragraph: insert after "
        "this paragraph (0 = at the start, null = at the end)"))
    heading: str = Field(default="", description="add_section only: the new section's heading")
    instruction: str = Field(description=(
        "For the writer: exactly what to change or write, what it must say (from the paper only) and what to keep"))
    rationale: str = Field(default="", description="One sentence for the author: why this edit resolves the issue(s)")


class UnaddressedIssue(BaseModel):
    issue_id: str
    reason: str = Field(description="Why editing the text cannot fix it, and what the author would have to do")


class RevisionPlanAnswer(BaseModel):
    model_config = ConfigDict(title="revision_plan")

    analysis: str = Field(default="", description="Short: which issues editing the text can fix, which need the author")
    edits: list[PlannedEdit] = Field(default_factory=list)
    not_addressed: list[UnaddressedIssue] = Field(default_factory=list)


# ── what the user reviews ─────────────────────────────────────

class ProposedEdit(BaseModel):
    id: str  # E1, E2, ...
    source: Literal["council", "plagiarism"]
    addresses: list[str] = Field(default_factory=list, description="Council issue ids or plagiarism finding ids")
    issues: list[str] = Field(default_factory=list, description="What each addressed issue says (for the user)")
    title: str  # e.g. 'Edited paragraph 2 of the “3.1 Data” section'
    part: str  # the part as the user knows it
    operation: ContentOperation
    before: str
    after: str  # a cite edit's text holds CITE_TOKEN where the new reference's marker goes
    reference: str = ""  # cite edits: the bibliography entry added with it
    rationale: str = ""
    warnings: list[str] = Field(default_factory=list)

    def shown_after(self) -> str:
        return self.after.replace(CITE_TOKEN, "[new reference]")


class NotAddressed(BaseModel):
    id: str  # council issue id or plagiarism finding id
    problem: str
    reason: str


class RevisionProposal(BaseModel):
    analysis: str = ""
    edits: list[ProposedEdit] = Field(default_factory=list)
    not_addressed: list[NotAddressed] = Field(default_factory=list)
    unavailable: str = ""  # why no revision could be proposed (no model configured, ...)
    input_tokens: int = 0
    output_tokens: int = 0
