"""
models.py — Pydantic Data Contracts & Type Safety
===================================================
Every data structure that crosses a boundary (API response, Redis payload,
worker result) is defined here as a strict Pydantic model. This ensures
serialization consistency across FastAPI ↔ Celery ↔ Next.js.
"""

from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Literal


# ╭──────────────────────────────────────────────────────────────────────╮
# │  Upload / Task Identification                                       │
# ╰──────────────────────────────────────────────────────────────────────╯

class UploadResponse(BaseModel):
    """Returned immediately by POST /api/upload."""
    task_id: str = Field(..., description="UUIDv4 identifying this processing job")


# ╭──────────────────────────────────────────────────────────────────────╮
# │  Extraction (Claude reads the paper)                                 │
# ╰──────────────────────────────────────────────────────────────────────╯

class ExtractionResult(BaseModel):
    """What Claude extracts from the paper (schema-checked JSON)."""
    extracted_title: str = Field(
        ..., description="The exact title of the research paper."
    )
    extracted_abstract: str = Field(
        ..., description="Verbatim text of the paper's original abstract."
    )
    claims: list[str] = Field(
        ...,
        min_length=1,
        description="3–5 standalone scientific sentences isolating novel contributions.",
    )
    search_queries: list[str] = Field(default_factory=list, description="Keyword queries for discovery")
    key_sentences: list[str] = Field(
        default_factory=list, description="Distinctive sentences to search as exact phrases on the web")


# ╭──────────────────────────────────────────────────────────────────────╮
# │  Phase B: Semantic Scholar Candidate Papers                          │
# ╰──────────────────────────────────────────────────────────────────────╯

class CandidatePaper(BaseModel):
    """A single paper returned by the Semantic Scholar API, carrying its
    pre-computed SPECTER v2 embedding for local similarity computation."""
    paper_id: str = Field(..., description="Semantic Scholar corpus ID or paperId")
    title: str
    abstract: str | None = None
    url: str | None = None
    embedding: list[float] | None = Field(
        None, description="768-dim SPECTER v2 dense vector (from Semantic Scholar or encoded locally)"
    )
    source: str = Field("semantic_scholar", description="semantic_scholar | web | web_agent")
    passages: list[str] = Field(
        default_factory=list, description="Full-text passages from Semantic Scholar snippet search")
    found_by: list[str] = Field(default_factory=list, description="Lanes that found it: semantic_scholar, web")
    pdf_url: str | None = None
    doi: str | None = None


class Evidence(BaseModel):
    """One passage of the uploaded paper aligned with a passage of a source."""
    upload_passage: str
    source_passage: str
    semantic_score: float = Field(..., description="Sentence-embedding cosine similarity")
    lexical_score: float = Field(..., description="Share of the upload passage's 5-word shingles found in the source")


# ╭──────────────────────────────────────────────────────────────────────╮
# │  Phase C & D: Match Result (with optional AI Reasoning)              │
# ╰──────────────────────────────────────────────────────────────────────╯

class MatchResult(BaseModel):
    """One candidate source compared with the uploaded paper, with its evidence and verdict."""
    source_text: str = Field(..., description="The uploaded abstract")
    matched_paper_title: str
    matched_paper_abstract: str | None = None
    matched_paper_url: str | None = None
    similarity_score: float = Field(
        ..., ge=0.0, le=1.0, description="Cosine similarity score [0, 1]"
    )
    is_flagged: bool = Field(
        ..., description="True when score exceeds the tier's risk threshold"
    )
    ai_reasoning: str | None = Field(
        None,
        description="2–3 sentence explanation of why the overlap exists",
    )
    matched_source: str | None = Field(None, description="Where the source was found")
    found_by: list[str] = Field(default_factory=list, description="Lanes that found it: semantic_scholar, web, web_agent")
    also_found_at: list[str] = Field(
        default_factory=list, description="Web copies of this source carrying the same matched passages")
    evidence: list[Evidence] = Field(default_factory=list)
    full_text_checked: bool = Field(False, description="True if the source's full text was fetched and aligned")
    basis: str | None = Field(
        None, description="What a flag rests on: copied_text | paraphrased_passages | reviewer_judgement")
    verdict: str | None = Field(
        None, description="copied | paraphrased | same_idea | related | unrelated (after verification)")


# ╭──────────────────────────────────────────────────────────────────────╮
# │  Final Report Payload (published to Redis & streamed via SSE)        │
# ╰──────────────────────────────────────────────────────────────────────╯

class FinalReport(BaseModel):
    """Complete analysis results published on the Redis channel upon
    worker completion and consumed by the Next.js frontend."""
    task_id: str
    extracted_title: str = ""
    extracted_abstract: str = ""
    claims: list[str] = Field(default_factory=list)
    verified_sources: list[MatchResult] = Field(
        default_factory=list,
        description="Sources whose text was fetched and checked passage by passage, most serious first",
    )
    sources_searched: dict[str, int] = Field(
        default_factory=dict, description="Candidates found per search source")
    plagiarism_percent: float = Field(
        0.0, description="Final aggregated plagiarism % from Claude, never below text_match_percent; 0 if nothing is flagged")
    text_match_percent: float = Field(
        0.0, description="Measured: share of the paper's words in sentences matching a flagged source")
    sentences_checked: int = Field(0, description="Sentences of the uploaded paper that were compared")
    sentences_matched: int = Field(0, description="Of those, how many match a flagged source")
    search_queries: list[str] = Field(default_factory=list, description="Keyword queries Claude derived")
    key_sentences: list[str] = Field(default_factory=list, description="Sentences searched as exact phrases")
    tier1_matches: list[MatchResult] = Field(
        default_factory=list,
        description="Top candidates by whole-paper SPECTER2 similarity (topic ranking, not evidence)",
    )
    is_novel: bool = Field(
        True, description="False if any source is verified as copied, paraphrased or the same idea"
    )
    final_judgement: str = Field(
        "", description="A 1-2 sentence summary of the paper's originality"
    )
    status: Literal["completed", "error"] = "completed"
    error_message: str | None = None


# ╭──────────────────────────────────────────────────────────────────────╮
# │  SSE Stream Event Envelope                                           │
# ╰──────────────────────────────────────────────────────────────────────╯

class StreamEvent(BaseModel):
    """Wrapper for every message published to Redis Pub/Sub and forwarded
    through the SSE /api/stream/{task_id} endpoint."""
    event_type: Literal["status", "result", "error"] = "status"
    data: str = Field(
        ..., description="Status string OR serialized JSON for final result"
    )
