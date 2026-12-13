"""
models.py — What the workflow needs from a plagiarism / novelty check
========================================================================
A deliberately small contract: the similarity-service's full report
(see docs/PLAGIARISM_CHECKER_PLAN.md) maps onto it in its adapter, so the
detection engine can change without touching the workflow.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

# how the paper's text relates to the source (labels from the plagiarism plan)
MatchLabel = Literal["quoted_cited", "cited_too_close", "uncited", "common"]


class SimilarityFinding(BaseModel):
    id: str
    part: str = Field(description="Where in the paper, e.g. 'the abstract' or 'section “2 Methods”'")
    text: str = Field(description="The paper's passage")
    source_title: str
    source_url: Optional[str] = None
    source_text: str = ""
    score: float = Field(ge=0.0, le=1.0)
    method: str = Field(description="exact / near_exact / paraphrase / idea")
    label: Optional[MatchLabel] = None


class FlaggedSource(BaseModel):
    """A source a passage was flagged against earlier: what a re-check compares a rewritten passage with."""

    title: str
    url: Optional[str] = None
    text: str = Field(default="", description="The source's matching passage(s)")


class CheckedSource(BaseModel):
    """A source the engine compared with the paper — shown in the plagiarism report."""
    title: str
    url: Optional[str] = None
    score: float = Field(ge=0, le=1, description="How similar the source is to the paper overall")
    flagged: bool = False
    verdict: Optional[str] = Field(default=None, description="copied | paraphrased | same_idea | related | unrelated")
    reasoning: Optional[str] = Field(default=None, description="Why the overlap exists, in the engine's words")
    full_text_checked: bool = False


class SimilarityReport(BaseModel):
    engine: str
    available: bool = Field(description="False when no engine is configured — the check did not run")
    similarity_index: Optional[float] = Field(default=None, description="Matched words ÷ checked words")
    plagiarism_percent: Optional[float] = Field(
        default=None, description="The engine's overall estimate (0-100), when it gives one")
    summary: str = Field(default="", description="The engine's one- or two-sentence verdict, when it gives one")
    findings: list[SimilarityFinding] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    sources: list[CheckedSource] = Field(default_factory=list, description="Sources compared, most serious first")
    sources_searched: dict[str, int] = Field(default_factory=dict, description="Candidates found per search")
    sentences_checked: Optional[int] = Field(default=None, description="Sentences of the paper compared")

    @property
    def flagged(self) -> list[SimilarityFinding]:
        """Findings a person must decide on (quoted and cited text and common phrases are fine)."""
        return [f for f in self.findings if f.label not in ("quoted_cited", "common")]
