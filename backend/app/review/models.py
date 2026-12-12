"""
models.py — What the LLM Council produces
============================================
Two kinds of models:

* answers the reviewers' models give (IndependentReview, CrossReview,
  Synthesis) — loose on purpose (scores are clamped and sections checked in
  code, so a slightly-off answer is repaired rather than lost);
* the stored ReviewReport — scores aggregated deterministically, issues with
  their consensus (who raised, confirmed or rejected them), the section they
  are about and whether their evidence quote occurs in the paper.

Reviewers are only ever named by letter (Reviewer A/B/C) to each other; the
report keeps which model each letter was.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


Severity = Literal["major", "minor"]
WHOLE_PAPER = "whole paper"
# criterion ids are plain strings in the models' answers (a model that writes "clarity" or "formatting"
# must not lose its whole review to a schema error); `rubric.criterion_id` maps them in code
_CRITERION = "A criterion id from the rubric, e.g. 'methodology'"


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ── what reviewers answer ─────────────────────────────────────

class ReviewerIssue(BaseModel):
    severity: Severity = Field(description="major: would block acceptance; minor: should be fixed")
    criterion: str = Field(description=_CRITERION)
    section: str = Field(description="One of the section names listed with the paper")
    problem: str = Field(description="What is wrong, specifically")
    evidence: str = Field(default="", description="A short exact quote from the paper (empty if something is missing)")
    suggestion: str = Field(description="A concrete change the author can make")


class CriterionScore(BaseModel):
    criterion: str = Field(description=_CRITERION)
    score: int = Field(description="1 to 5, using the rubric's anchors")
    rationale: str = Field(description="One or two sentences: why this score")


class IndependentReview(BaseModel):
    model_config = ConfigDict(title="independent_review")

    analysis: str = Field(description="Your overall assessment, written BEFORE scoring (4-8 sentences)")
    scores: list[CriterionScore]
    strengths: list[str] = Field(default_factory=list)
    issues: list[ReviewerIssue] = Field(default_factory=list)
    confidence: int = Field(default=3, description="1 (guessing) to 5 (expert, certain)")


class ScoreRevision(BaseModel):
    criterion: str = Field(description=_CRITERION)
    score: int = Field(description="Your final score 1-5 after reading the other reviews")
    stance: Literal["agree", "partly", "disagree"] = Field(description="Your view of the other reviewers' scores")
    comment: str = ""


class IssueVerdict(BaseModel):
    issue_id: str = Field(description="The id of another reviewer's issue, e.g. 'B2'")
    verdict: Literal["confirm", "reject"]
    reason: str = ""


class CrossReview(BaseModel):
    model_config = ConfigDict(title="cross_review")

    scores: list[ScoreRevision]
    issue_verdicts: list[IssueVerdict] = Field(default_factory=list)
    missed_issues: list[ReviewerIssue] = Field(default_factory=list,
                                               description="Important problems the others showed you that you missed")


class MergedIssue(BaseModel):
    source_ids: list[str] = Field(description="Ids of the issues this one merges, e.g. ['A1', 'C3']")
    severity: Severity
    criterion: str = Field(description=_CRITERION)
    section: str
    problem: str
    suggestion: str


class DisagreementNote(BaseModel):
    criterion: str = Field(description=_CRITERION)
    explanation: str = Field(description="What the reviewers disagree about, and why")


class Synthesis(BaseModel):
    model_config = ConfigDict(title="council_synthesis")

    summary: str = Field(description="3-5 sentences: the council's overall assessment")
    strengths: list[str] = Field(default_factory=list)
    issues: list[MergedIssue] = Field(default_factory=list)
    suggestions: list[str] = Field(default_factory=list, description="The most valuable changes, most important first")
    disagreements: list[DisagreementNote] = Field(default_factory=list)


# ── the stored report ─────────────────────────────────────────

class ReviewerInfo(BaseModel):
    letter: str
    model: str = Field(description="'<Provider> (<model>)'")
    status: Literal["ok", "no_cross_review", "failed"]
    confidence: Optional[int] = None
    note: str = ""


class CriterionResult(BaseModel):
    id: str
    name: str
    assessed_by: Literal["council", "formatting checks"] = "council"
    score: Optional[float] = Field(default=None, description="Mean of the reviewers' final scores (1-5)")
    scores: dict[str, int] = Field(default_factory=dict, description="Reviewer letter → final score")
    initial_scores: dict[str, int] = Field(default_factory=dict, description="Before cross-review")
    spread: Optional[int] = None
    passed: Optional[bool] = None
    rationales: dict[str, str] = Field(default_factory=dict)
    note: str = ""


class CouncilIssue(BaseModel):
    id: str
    severity: Severity
    criterion: str
    section: str
    problem: str
    suggestion: str
    evidence: str = ""
    evidence_found: bool = Field(default=False, description="The evidence quote occurs in the paper")
    raised_by: list[str] = Field(default_factory=list)
    confirmed_by: list[str] = Field(default_factory=list)
    rejected_by: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list, description="Reviewer issue ids merged into this one")


class Disagreement(BaseModel):
    criterion: str
    name: str
    scores: dict[str, int]
    explanation: str = ""


class TokenUsage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0


class ReviewReport(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    session_id: str
    version_id: str
    run_id: Optional[str] = None
    rubric_version: str
    content_hash: str = Field(description="Paper text + journal + requirements the review was based on")
    available: bool = Field(description="False when the council could not review (see limitations)")
    overall: Optional[float] = None
    passed: Optional[bool] = None
    pass_score: float
    summary: str = ""
    criteria: list[CriterionResult] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    issues: list[CouncilIssue] = Field(default_factory=list)
    dismissed_issues: int = Field(default=0, description="Issues the other reviewers rejected")
    suggestions: list[str] = Field(default_factory=list)
    disagreements: list[Disagreement] = Field(default_factory=list)
    reviewers: list[ReviewerInfo] = Field(default_factory=list)
    synthesized_by: str = ""
    limitations: list[str] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    created_at: datetime = Field(default_factory=_now)

    @property
    def failed_criteria(self) -> list[CriterionResult]:
        return [c for c in self.criteria if c.assessed_by == "council" and c.passed is False]

    @property
    def major_issues(self) -> list[CouncilIssue]:
        return [i for i in self.issues if i.severity == "major"]

    def headline(self) -> str:
        """One line for timelines and the ledger."""
        if not self.available:
            return "Not reviewed — " + (" ".join(self.limitations) or "the council could not run.")
        failed = self.failed_criteria
        verdict = ("every criterion at {:g} or above".format(self.pass_score) if not failed else
                   f"below {self.pass_score:g}: " + ", ".join(f"{c.name.lower()} ({c.score:.1f})" for c in failed))
        majors = len(self.major_issues)
        return (f"Council score {self.overall:.1f}/5 — {verdict}; "
                f"{majors} major and {len(self.issues) - majors} minor issue(s).")
