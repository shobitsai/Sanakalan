"""
models.py — Journal Requirement Contracts
============================================
Two shapes of the same rules:

* `JournalProfile` — ONE layer as written in a profile file. Its
  `requirements` are PARTIAL (only what this layer changes).
* `JournalRequirements` — the fully RESOLVED rule set after merging
  every layer (base → publisher → journal → article type → user
  overrides). This is the only shape downstream components see
  (Formatting Agent, renderer, validator).

Rule models deliberately have NO default values: every default lives in
profiles/base.yaml, so the data — not the code — is the single source
of truth. `extra="forbid"` makes a typo in a profile fail at startup.
"""

from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


TexEngine = Literal["lualatex", "pdflatex", "xelatex"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ════════════════════════════════════════════════════════════
# Rule groups (resolved form)
# ════════════════════════════════════════════════════════════


class TemplateRules(_Strict):
    """How the document is rendered (consumed by the formatting tool)."""

    template: str = Field(description="Renderer template id, e.g. 'ieee.tex.j2'")
    engine: TexEngine = Field(description="TeX engine the document class is compiled with")
    document_class: str
    class_options: list[str]
    packages: list[str]
    bibliography_style: str


class LayoutRules(_Strict):
    """Page layout the output must comply with."""

    columns: Literal[1, 2]
    font_family: str
    font_size_pt: int
    line_spacing: float
    paper: Literal["a4", "letter"]
    margins: Optional[str] = Field(
        description="geometry options; null = the document class controls margins"
    )


class AbstractRules(_Strict):
    required: bool
    min_words: Optional[int]
    max_words: Optional[int]
    structured: bool
    structured_headings: list[str]


class KeywordRules(_Strict):
    required: bool
    label: str = Field(description="Heading used by the venue, e.g. 'Index Terms'")
    min_count: Optional[int]
    max_count: Optional[int]


class HighlightRules(_Strict):
    required: bool
    min_count: Optional[int]
    max_count: Optional[int]
    max_chars_each: Optional[int]


class SubjectClassificationRules(_Strict):
    required: bool
    scheme: Optional[str] = Field(description="e.g. 'ACM CCS 2012', 'AMS MSC2020'")
    heading: Optional[str] = Field(description="Heading the classification appears under, e.g. 'CCS Concepts'")


class FrontMatterRules(_Strict):
    title_max_words: Optional[int]
    require_authors: bool
    require_affiliations: bool
    require_affiliation_country: bool = Field(
        description="Each affiliation must end with a country (acmart requires one)"
    )
    abstract: AbstractRules
    keywords: KeywordRules
    highlights: HighlightRules
    subject_classification: SubjectClassificationRules


class StructureRules(_Strict):
    required_sections: list[str] = Field(description="Canonical names, in expected order")
    enforce_order: bool
    max_heading_depth: Literal[1, 2, 3, 4]
    section_aliases: dict[str, list[str]] = Field(
        description="Canonical section name → accepted alternative headings"
    )
    unnumbered_sections: list[str] = Field(
        description="Headings rendered without a number (e.g. Acknowledgements)"
    )
    statement_headings: dict[str, list[str]] = Field(
        description="Mandatory statement id → headings that satisfy it"
    )

    def matches(self, canonical: str, heading: str) -> bool:
        """True if `heading` is the canonical section or one of its aliases."""
        wanted = {canonical, *self.section_aliases.get(canonical, [])}
        return heading.strip().casefold() in {w.casefold() for w in wanted}


class LengthLimits(_Strict):
    max_pages: Optional[int]
    max_words: Optional[int]
    max_figures: Optional[int]
    max_tables: Optional[int]
    max_references: Optional[int]


class CitationRules(_Strict):
    style: Literal["numeric", "author-year"]
    reference_format: str = Field(description="e.g. 'IEEE', 'ACM', 'Harvard'")
    order: Literal["appearance", "any"] = Field(
        default="any", description="appearance: numbered in the order first cited (IEEE, Elsevier numbered)")


class SubmissionRules(_Strict):
    double_blind: bool
    line_numbers: bool


class JournalRules(_Strict):
    """The complete rule body (what layers merge into)."""

    template: TemplateRules
    layout: LayoutRules
    front_matter: FrontMatterRules
    structure: StructureRules
    limits: LengthLimits
    citations: CitationRules
    submission: SubmissionRules
    mandatory_statements: list[str] = Field(
        description="Declarations that must appear, e.g. 'data_availability'"
    )
    guidance: list[str] = Field(
        description="Soft rules: given to the agent as context, not machine-checked"
    )


class JournalRequirements(JournalRules):
    """Resolved, ready-to-use requirements for one journal + article type."""

    profile_id: str
    profile_version: str
    name: str
    publisher: str
    article_type: str
    article_type_label: str
    source_url: Optional[str]
    layers: list[str] = Field(description="Applied layers, root first (for traceability)")


# ════════════════════════════════════════════════════════════
# Profile layers (as written in profile files)
# ════════════════════════════════════════════════════════════


class ArticleTypeLayer(_Strict):
    label: Optional[str] = None
    description: Optional[str] = None
    requirements: dict[str, Any] = Field(default_factory=dict)


class JournalProfile(_Strict):
    """One layer of the inheritance chain. `requirements` is partial."""

    id: str
    name: str
    publisher: str
    version: str
    description: str = ""
    source_url: Optional[str] = None
    extends: Optional[str] = None
    selectable: bool = True
    default_article_type: Optional[str] = None
    requirements: dict[str, Any] = Field(default_factory=dict)
    article_types: dict[str, ArticleTypeLayer] = Field(default_factory=dict)


# ════════════════════════════════════════════════════════════
# Catalog views (for the journal selector)
# ════════════════════════════════════════════════════════════


class ArticleTypeSummary(BaseModel):
    id: str
    label: str
    description: str
    document_class: str


class JournalSummary(BaseModel):
    """What the journal selector shows for one profile."""

    id: str
    name: str
    publisher: str
    description: str
    version: str
    source_url: Optional[str]
    default_article_type: str
    article_types: list[ArticleTypeSummary]
    # quick facts of the default article type, for display
    document_class: str
    columns: int
    font_size_pt: int
    citation_style: str
