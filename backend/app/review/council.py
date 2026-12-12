"""
council.py — The LLM Council: independent reviews → cross-review → synthesis
===============================================================================
1. Independent reviews, in parallel: every reviewer model reads the paper,
   the journal's requirements and the rubric, writes its analysis, then
   scores each criterion and lists strengths and issues (with section and
   an exact evidence quote).
2. Cross-review, in parallel: each reviewer reads the others' reviews,
   anonymised as Reviewer A/B/C, gives its final score per criterion (and
   whether it agrees), and confirms or rejects their issues.
3. Aggregation, in code (no model does arithmetic): a criterion's score is
   the mean of the reviewers' final scores; its spread marks disagreement;
   an issue the council rejects (more rejections than support) is dismissed.
4. Synthesis: one model merges duplicate issues and writes the summary,
   strengths, suggestions and the disagreements; if it fails, a plain
   synthesis is built in code — the report never depends on it.

Degrades instead of failing: a reviewer that errors is left out (the report
says so), and the council runs while at least `min_reviewers` answer. Once
the token budget is spent, cross-review and synthesis are skipped.
"""

from __future__ import annotations

import asyncio
import json
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from statistics import mean
from typing import Any, Callable, Optional

from langchain_core.messages import HumanMessage, SystemMessage

from app.llm import AbstractLLMProvider
from app.llm.structured import Usage, ask_structured
from app.review.context import (
    ReviewInput,
    content_hash,
    evidence_found,
    match_section,
    paper_text,
    requirements_text,
    section_names,
)
from app.review.models import (
    CouncilIssue,
    CriterionResult,
    CrossReview,
    Disagreement,
    IndependentReview,
    ReviewerInfo,
    ReviewerIssue,
    ReviewReport,
    Synthesis,
    TokenUsage,
)
from app.review.rubric import (
    CRITERIA, FORMATTING, FORMATTING_NAME, RUBRIC_VERSION, criteria_text, criterion_id, name_of, rubric_text,
)

logger = logging.getLogger(__name__)

Progress = Callable[[str], None]
LETTERS = "ABCDEFGH"


def _quiet(_message: str) -> None:
    pass


class ReviewCouncil(ABC):
    @abstractmethod
    async def review(self, paper: ReviewInput, progress: Progress = _quiet) -> ReviewReport:
        """The council's report on the paper (`available=False` when it could not review)."""


@dataclass(frozen=True)
class CouncilMember:
    provider: AbstractLLMProvider
    max_paper_chars: Optional[int] = None  # a shorter paper budget for this model (provider limits)


@dataclass(frozen=True)
class CouncilSettings:
    min_reviewers: int = 2
    cross_review: bool = True
    pass_score: float = 3.0
    disagreement_spread: int = 2
    max_paper_chars: int = 60_000
    token_budget: int = 400_000


def _empty_report(paper: ReviewInput, pass_score: float, limitation: str,
                  reviewers: Optional[list[ReviewerInfo]] = None, usage: Optional[Usage] = None) -> ReviewReport:
    return ReviewReport(
        session_id=paper.session_id, version_id=paper.version_id, run_id=paper.run_id, rubric_version=RUBRIC_VERSION,
        content_hash=content_hash(paper.manuscript, paper.requirements), available=False, pass_score=pass_score,
        limitations=[limitation], reviewers=reviewers or [],
        usage=TokenUsage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens) if usage else TokenUsage(),
    )


class UnavailableReviewCouncil(ReviewCouncil):
    """No reviewer models are configured (or the council is turned off): nothing is reviewed."""

    def __init__(self, reason: str, pass_score: float = 3.0) -> None:
        self._reason = reason
        self._pass_score = pass_score

    async def review(self, paper: ReviewInput, progress: Progress = _quiet) -> ReviewReport:
        return _empty_report(paper, self._pass_score, self._reason)


# ── prompts ───────────────────────────────────────────────────

_INDEPENDENT = """You are Reviewer {letter}, one of several independent reviewers on a review council assessing a
manuscript submitted to {journal} as a {article_type}. Review it as a careful, fair senior referee would:
rigorous, specific and constructive.

1. Read the whole paper and the journal's requirements.
2. Write your analysis first, before any score.
3. Score EVERY criterion of the rubric from 1 to 5 using its anchors (3 = acceptable with clear weaknesses).
   Judge only what the paper shows. Do not reward length or verbosity, and do not penalise a paper for
   being short in itself.
4. List specific strengths (no generic praise).
5. List issues. For each: severity (major = would block acceptance; minor = should be fixed), the criterion
   it affects, the section it is in (one of the SECTION NAMES exactly, or "whole paper"), the problem, an
   exact short quote from the paper as evidence (at most 30 words; empty when the problem is that something
   is missing) and a concrete suggestion the author can act on. Never invent content the paper does not have.
6. Give your confidence from 1 (guessing) to 5 (expert, certain).

The layout, fonts and template are checked separately: do not review formatting.

RUBRIC
{rubric}"""

_CROSS = """You are Reviewer {letter} on a review council for a manuscript submitted to {journal}. You reviewed it
independently; now read the other reviewers' reviews (anonymised by letter), with their evidence quotes, and
reconsider your view where you disagree.

1. For EVERY criterion give your final score from 1 to 5. Change your score only if the other reviews or the
   paper convince you. Say whether you agree with the others' scores (agree / partly / disagree) and why.
2. For each issue raised by the OTHER reviewers (ids such as "{other}1"), confirm it if the paper supports it,
   or reject it if it is wrong, unfair or not supported by its evidence, with a short reason.
3. Add any important problem the other reviews made you notice that nobody raised (same fields as issues).
   Do not repeat issues that were already raised.

CRITERIA
{criteria}"""

_SYNTHESIS = """You chair a review council. Combine the reviewers' work into one report for the author. The
scores are already computed: do not change or restate them as numbers.

- summary: 3-5 sentences, the council's overall assessment; mention the weakest criteria.
- strengths: merge duplicates, keep them specific; at most 6.
- issues: merge issues that describe the same problem (list all their ids in source_ids). Every issue id you
  are given must appear in exactly one merged issue. Keep the most precise wording, the issue's section and a
  concrete suggestion.
- suggestions: the most valuable changes for the author, most important first; at most 8.
- disagreements: for each disputed criterion, explain what the reviewers disagree about and why."""


@dataclass
class _Reviewer:
    letter: str
    provider: AbstractLLMProvider
    max_paper_chars: int
    review: Optional[IndependentReview] = None
    cross: Optional[CrossReview] = None
    issues: dict[str, ReviewerIssue] = field(default_factory=dict)  # id → issue
    error: str = ""
    cross_error: str = ""

    @property
    def label(self) -> str:
        return self.provider.describe()


def _clamp(score: Any) -> int:
    try:
        return max(1, min(5, int(round(float(score)))))
    except (TypeError, ValueError):
        return 3


def _error_text(exc: BaseException) -> str:
    """A short, plain reason (provider errors carry long JSON bodies and account ids)."""
    text = str(exc)
    lowered = text.casefold()
    if "413" in text or "request too large" in lowered or "tokens per minute" in lowered:
        return "the request was larger than the provider allows per minute"
    if "429" in text or "rate limit" in lowered or "resource_exhausted" in lowered or "quota" in lowered:
        return "rate-limited or out of quota at the provider"
    if "model_not_found" in lowered or "not_found" in lowered or "404" in text:
        return "the model is not available to this API key"
    if "401" in text or "403" in text or "api key" in lowered or "permission" in lowered:
        return "the provider refused the API key"
    if "timed out" in lowered or "timeout" in lowered:
        return "timed out"
    if type(exc).__name__ == "StructuredOutputError" or "tool_use_failed" in lowered:
        return "its answer could not be read"
    first = text.strip().splitlines()[0] if text.strip() else type(exc).__name__
    return first[:160]


class LLMReviewCouncil(ReviewCouncil):
    def __init__(self, reviewers: list[AbstractLLMProvider | CouncilMember], synthesizer: Optional[AbstractLLMProvider],
                 settings: CouncilSettings) -> None:
        if not reviewers:
            raise ValueError("The council needs at least one reviewer model")
        members = [r if isinstance(r, CouncilMember) else CouncilMember(r) for r in reviewers]
        self._reviewers = members[: len(LETTERS)]
        self._synthesizer = synthesizer
        self._settings = settings

    async def review(self, paper: ReviewInput, progress: Progress = _quiet) -> ReviewReport:
        s = self._settings
        usage = Usage()
        manuscript, requirements = paper.manuscript, paper.requirements
        full_text, _ = paper_text(manuscript, 10**9)
        names = section_names(manuscript)
        header = (f"THE JOURNAL'S REQUIREMENTS\n{requirements_text(requirements)}\n\n"
                  f"SECTION NAMES (use one of these for every issue): {json.dumps(names, ensure_ascii=False)}")
        council = [_Reviewer(LETTERS[i], m.provider, min(m.max_paper_chars or s.max_paper_chars, s.max_paper_chars))
                   for i, m in enumerate(self._reviewers)]
        limitations = []
        for r in council:
            if paper_text(manuscript, r.max_paper_chars)[1]:
                limitations.append(f"Reviewer {r.letter} read a shortened text of about {r.max_paper_chars:,} "
                                   "characters (every section, each cut to its share).")

        def context(r: _Reviewer) -> str:
            return f"{header}\n\nTHE PAPER\n{paper_text(manuscript, r.max_paper_chars)[0]}"

        # the cross-review restates the paper only by its title and abstract: reviewers argue from the reviews
        # and their evidence quotes (and the request stays within small per-minute token limits)
        brief = (f"{header}\n\nTHE PAPER (title and abstract; you read all of it before)\n"
                 f"TITLE: {manuscript.title}\nABSTRACT: {manuscript.abstract}")

        # 1. independent reviews
        progress(f"LLM Council: {len(council)} reviewers are reading the paper independently...")
        await asyncio.gather(*(self._independent(r, requirements, context(r), usage) for r in council))
        active = [r for r in council if r.review is not None]
        for r in council:
            if r.error:
                limitations.append(f"Reviewer {r.letter} ({r.label}) did not answer: {r.error}")
        if len(active) < max(1, s.min_reviewers):
            infos = [self._info(r) for r in council]
            return _empty_report(paper, s.pass_score,
                                 f"Only {len(active)} of {len(council)} reviewers answered (at least "
                                 f"{s.min_reviewers} are needed). " + " ".join(limitations), infos, usage)
        for r in active:
            r.issues = {f"{r.letter}{i}": issue for i, issue in enumerate(r.review.issues, start=1)}

        # 2. cross-review
        if s.cross_review and len(active) > 1:
            if usage.total >= s.token_budget:
                limitations.append("Cross-review skipped: the council's token budget was used up.")
            else:
                progress("LLM Council: reviewers are cross-reviewing each other's reviews (anonymised)...")
                await asyncio.gather(*(self._cross_review(r, active, requirements, brief, usage) for r in active))
                for r in active:
                    if r.cross_error:
                        limitations.append(f"Reviewer {r.letter} gave no cross-review ({r.cross_error}); "
                                           "its first scores count.")

        # 3. aggregation
        criteria = self._criteria(active, paper)
        issues, dismissed = self._issues(active, names, full_text)
        scored = [c.score for c in criteria if c.assessed_by == "council" and c.score is not None]
        overall = round(mean(scored), 2) if scored else None
        disagreements = [Disagreement(criterion=c.id, name=c.name, scores=c.scores,
                                      explanation=" ".join(f"{k}: {v}" for k, v in c.rationales.items()))
                         for c in criteria if c.spread is not None and c.spread >= s.disagreement_spread]

        # 4. synthesis
        report = ReviewReport(
            session_id=paper.session_id, version_id=paper.version_id, run_id=paper.run_id,
            rubric_version=RUBRIC_VERSION, content_hash=content_hash(manuscript, requirements), available=True,
            overall=overall, passed=overall is not None and all(c.passed for c in criteria if c.passed is not None),
            pass_score=s.pass_score, criteria=criteria, issues=issues, dismissed_issues=dismissed,
            disagreements=disagreements, reviewers=[self._info(r) for r in council], limitations=limitations,
        )
        synthesis = None
        if self._synthesizer is not None and usage.total < s.token_budget:
            progress("LLM Council: synthesising one report...")
            synthesis = await self._synthesise(report, active, usage)
        elif self._synthesizer is not None:
            report.limitations.append("Synthesis skipped: the council's token budget was used up.")
        self._finish(report, active, synthesis, names, full_text)
        report.usage = TokenUsage(input_tokens=usage.input_tokens, output_tokens=usage.output_tokens)
        return report

    # ── the model calls ──────────────────────────────────────

    async def _independent(self, r: _Reviewer, requirements: Any, context: str, usage: Usage) -> None:
        system = _INDEPENDENT.format(letter=r.letter, journal=requirements.name,
                                     article_type=requirements.article_type_label, rubric=rubric_text())
        try:
            r.review, used = await ask_structured(r.provider.get_chat_model(), IndependentReview,
                                                  [SystemMessage(content=system), HumanMessage(content=context)])
            usage.add(used)
        except Exception as exc:  # one reviewer failing must not stop the council
            logger.warning("Reviewer %s (%s) failed: %s", r.letter, r.label, exc, exc_info=True)
            r.error = _error_text(exc)

    async def _cross_review(self, r: _Reviewer, active: list[_Reviewer], requirements: Any, context: str,
                            usage: Usage) -> None:
        others = [o for o in active if o is not r]
        system = _CROSS.format(letter=r.letter, journal=requirements.name, other=others[0].letter,
                               criteria=criteria_text())
        reviews = "\n\n".join(f"REVIEW BY REVIEWER {o.letter}\n{self._as_json(o)}" for o in others)
        body = f"{context}\n\nYOUR OWN REVIEW (Reviewer {r.letter})\n{self._as_json(r)}\n\nTHE OTHER REVIEWS\n{reviews}"
        try:
            r.cross, used = await ask_structured(r.provider.get_chat_model(), CrossReview,
                                                 [SystemMessage(content=system), HumanMessage(content=body)])
            usage.add(used)
        except Exception as exc:
            logger.warning("Cross-review by %s (%s) failed: %s", r.letter, r.label, exc, exc_info=True)
            r.cross_error = _error_text(exc)
            return
        start = len(r.issues) + 1
        for i, issue in enumerate(r.cross.missed_issues, start=start):
            r.issues[f"{r.letter}{i}"] = issue

    async def _synthesise(self, report: ReviewReport, active: list[_Reviewer], usage: Usage) -> Optional[Synthesis]:
        material = {
            "criteria": [{"criterion": c.id, "name": c.name, "score": c.score, "scores": c.scores,
                          "rationales": c.rationales} for c in report.criteria if c.assessed_by == "council"],
            "disputed_criteria": [d.criterion for d in report.disagreements],
            "strengths": {r.letter: r.review.strengths for r in active},
            "analyses": {r.letter: r.review.analysis for r in active},
            "issues": [{"id": i.sources[0], "severity": i.severity, "criterion": i.criterion, "section": i.section,
                        "problem": i.problem, "evidence": i.evidence, "suggestion": i.suggestion,
                        "raised_by": i.raised_by, "confirmed_by": i.confirmed_by} for i in report.issues],
        }
        try:
            result, used = await ask_structured(
                self._synthesizer.get_chat_model(), Synthesis,
                [SystemMessage(content=_SYNTHESIS),
                 HumanMessage(content=json.dumps(material, ensure_ascii=False, indent=1))])
            usage.add(used)
            report.synthesized_by = self._synthesizer.describe()
            return result
        except Exception as exc:
            logger.warning("Council synthesis failed: %s", exc, exc_info=True)
            report.limitations.append(f"The synthesis model did not answer ({_error_text(exc)}); "
                                      "the report was combined without it.")
            return None

    @staticmethod
    def _as_json(r: _Reviewer) -> str:
        """A review as the others read it (compact: small providers count every token)."""
        return json.dumps({
            "scores": {criterion_id(s.criterion): [_clamp(s.score), s.rationale] for s in r.review.scores},
            "issues": [{"id": key, **issue.model_dump(exclude_defaults=True)} for key, issue in r.issues.items()],
        }, ensure_ascii=False, separators=(",", ":"))

    # ── aggregation ──────────────────────────────────────────

    def _criteria(self, active: list[_Reviewer], paper: ReviewInput) -> list[CriterionResult]:
        s = self._settings
        results = [self._formatting_row(paper)]
        for cid, criterion in CRITERIA.items():
            initial, final, rationales = {}, {}, {}
            for r in active:
                first = next((x for x in reversed(r.review.scores) if criterion_id(x.criterion) == cid), None)
                if first is None:
                    continue
                initial[r.letter] = final[r.letter] = _clamp(first.score)
                rationales[r.letter] = first.rationale
                revised = next((x for x in reversed(r.cross.scores) if criterion_id(x.criterion) == cid),
                               None) if r.cross else None
                if revised is not None:
                    final[r.letter] = _clamp(revised.score)
                    if revised.comment and final[r.letter] != initial[r.letter]:
                        rationales[r.letter] = f"{first.rationale} (after cross-review: {revised.comment})"
            if not final:
                results.append(CriterionResult(id=cid, name=criterion.name, note="No reviewer scored this criterion."))
                continue
            score = round(mean(final.values()), 2)
            results.append(CriterionResult(
                id=cid, name=criterion.name, score=score, scores=final, initial_scores=initial,
                spread=max(final.values()) - min(final.values()), passed=score >= s.pass_score, rationales=rationales,
            ))
        return results

    @staticmethod
    def _formatting_row(paper: ReviewInput) -> CriterionResult:
        status = paper.formatting_status
        if status in ("passed", "failed"):
            return CriterionResult(id=FORMATTING, name=FORMATTING_NAME, assessed_by="formatting checks",
                                   passed=status == "passed", note=paper.formatting_summary)
        return CriterionResult(id=FORMATTING, name=FORMATTING_NAME, assessed_by="formatting checks",
                               note="Checked by the formatting stage against the journal's rules, not by the council.")

    def _issues(self, active: list[_Reviewer], names: list[str], full_text: str) -> tuple[list[CouncilIssue], int]:
        verdicts: dict[str, dict[str, str]] = {}  # issue id → reviewer letter → confirm / reject
        for r in active:
            for v in (r.cross.issue_verdicts if r.cross else []):
                owner = v.issue_id[:1]
                if owner != r.letter and any(v.issue_id in o.issues for o in active):
                    verdicts.setdefault(v.issue_id, {})[r.letter] = v.verdict
        kept, dismissed = [], 0
        for r in active:
            for key, issue in r.issues.items():
                votes = verdicts.get(key, {})
                confirmed = sorted(k for k, v in votes.items() if v == "confirm")
                rejected = sorted(k for k, v in votes.items() if v == "reject")
                if len(rejected) > 1 + len(confirmed):  # the council does not support it
                    dismissed += 1
                    continue
                evidence = issue.evidence.strip()
                kept.append(CouncilIssue(
                    id=key, severity=issue.severity, criterion=criterion_id(issue.criterion),
                    section=match_section(issue.section, names), problem=issue.problem.strip(),
                    suggestion=issue.suggestion.strip(), evidence=evidence,
                    evidence_found=evidence_found(evidence, full_text),
                    raised_by=[r.letter], confirmed_by=confirmed, rejected_by=rejected, sources=[key],
                ))
        return kept, dismissed

    def _finish(self, report: ReviewReport, active: list[_Reviewer], synthesis: Optional[Synthesis],
                names: list[str], full_text: str) -> None:
        """Summary, strengths, merged issues and suggestions — from the synthesis, or plainly in code."""
        by_id = {i.sources[0]: i for i in report.issues}
        merged: list[CouncilIssue] = []
        used: set[str] = set()
        if synthesis is not None:
            for m in synthesis.issues:
                ids = [i for i in dict.fromkeys(m.source_ids) if i in by_id and i not in used]
                if not ids:
                    continue
                used.update(ids)
                parts = [by_id[i] for i in ids]
                evidence = next((p for p in parts if p.evidence_found), None) or next(
                    (p for p in parts if p.evidence), parts[0])
                section = match_section(m.section, names)
                merged.append(CouncilIssue(
                    id="", severity="major" if any(p.severity == "major" for p in parts) else m.severity,
                    criterion=criterion_id(m.criterion),
                    section=section if section in names[:-1] else parts[0].section,
                    problem=m.problem.strip() or parts[0].problem, suggestion=m.suggestion.strip() or parts[0].suggestion,
                    evidence=evidence.evidence, evidence_found=evidence.evidence_found,
                    raised_by=sorted(raised := {x for p in parts for x in p.raised_by}),
                    # a reviewer who raised the problem itself does not also "confirm" it
                    confirmed_by=sorted({x for p in parts for x in p.confirmed_by} - raised),
                    rejected_by=sorted({x for p in parts for x in p.rejected_by} - raised), sources=ids,
                ))
            notes = {d.criterion: d.explanation for d in synthesis.disagreements}
            for d in report.disagreements:
                d.explanation = notes.get(d.criterion) or d.explanation
            report.summary = synthesis.summary.strip()
            report.strengths = [x.strip() for x in synthesis.strengths if x.strip()][:6]
            report.suggestions = [x.strip() for x in synthesis.suggestions if x.strip()][:8]
        merged.extend(by_id[i] for i in by_id if i not in used)  # anything the synthesis left out
        merged.sort(key=lambda i: (i.severity != "major", -(len(i.raised_by) + len(i.confirmed_by))))
        for n, issue in enumerate(merged, start=1):
            issue.id = f"I{n}"
        report.issues = merged
        if not report.summary:
            report.summary = self._plain_summary(report, len(active))
        if not report.strengths:
            report.strengths = _unique(x for r in active for x in r.review.strengths)[:6]
        if not report.suggestions:
            report.suggestions = _unique(i.suggestion for i in merged)[:8]

    @staticmethod
    def _plain_summary(report: ReviewReport, reviewers: int) -> str:
        scored = sorted((c for c in report.criteria if c.score is not None), key=lambda c: c.score)
        if not scored:
            return f"{reviewers} reviewers reviewed the paper but gave no scores."
        weakest, strongest = scored[0], scored[-1]
        return (f"{reviewers} reviewers gave the paper an overall {report.overall:.1f}/5. Strongest: "
                f"{strongest.name.lower()} ({strongest.score:.1f}); weakest: {weakest.name.lower()} "
                f"({weakest.score:.1f}). {len(report.major_issues)} major issue(s) need attention.")

    @staticmethod
    def _info(r: _Reviewer) -> ReviewerInfo:
        if r.review is None:
            return ReviewerInfo(letter=r.letter, model=r.label, status="failed", note=r.error)
        return ReviewerInfo(letter=r.letter, model=r.label, status="no_cross_review" if r.cross_error else "ok",
                            confidence=_clamp(r.review.confidence), note=r.cross_error)


def _unique(items: Any) -> list[str]:
    seen, out = set(), []
    for item in items:
        key = " ".join(str(item).casefold().split())
        if key and key not in seen:
            seen.add(key)
            out.append(str(item).strip())
    return out


__all__ = ["CouncilMember", "CouncilSettings", "LLMReviewCouncil", "ReviewCouncil", "UnavailableReviewCouncil", "name_of"]
