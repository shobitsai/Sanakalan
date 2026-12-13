"""
reviser.py — The Revision Agent: from findings to edits the user reviews
===========================================================================
    plagiarism decisions   rewrite → the flagged paragraph reworded
                           cite    → the source added to the references and
                                     its marker placed after the passage
                           retain  → nothing
    council issues         the planner picks targeted edits; each is drafted
                           by the ContentEditor (one part, nothing else
                           changed, citations checked)

Every edit is drafted against the same version and keeps its own address;
`apply.apply_edits` later places the accepted ones without another LLM call.
Issues no edit can fix are returned with the reason, never papered over.
"""

from __future__ import annotations

import logging
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable, Optional

from app.agent import content_parts as parts
from app.agent.assistant import ContentAssistant
from app.agent.content_ops import AppliedEdit, ContentEditor, ContentOpError
from app.agent.content_parts import PartNotFoundError, PartRef
from app.agent.instructions import ContentOperation
from app.documents import Manuscript
from app.requirements.parser import occurs_in
from app.review.models import CouncilIssue, CriterionResult
from app.revision.citations import CitationLookup, same_title
from app.revision.models import CITE_TOKEN, NotAddressed, PlannedEdit, ProposedEdit, RevisionProposal
from app.revision.planner import RevisionPlanner
from app.similarity import SimilarityFinding

logger = logging.getLogger(__name__)

REWRITE, CITE = "rewrite", "cite"
Progress = Callable[[str], None]


def model_error(exc: BaseException, limit: int = 160) -> str:
    """A short, readable reason for a failed model call (quota, timeout, ...)."""
    text = " ".join(str(exc).split()) or type(exc).__name__
    if "RESOURCE_EXHAUSTED" in text or "rate limit" in text.casefold() or " 429" in f" {text}":
        return "the model's quota or rate limit is used up — try again later"
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass
class RevisionInput:
    manuscript: Manuscript
    issues: list[CouncilIssue] = field(default_factory=list)  # the council's (not dismissed) issues
    failed: list[CriterionResult] = field(default_factory=list)  # criteria below the pass mark
    findings: list[SimilarityFinding] = field(default_factory=list)
    decisions: dict[str, Optional[str]] = field(default_factory=dict)  # finding id → rewrite / cite / retain


class RevisionAgent(ABC):
    @abstractmethod
    async def propose(self, data: RevisionInput, progress: Progress = lambda _: None) -> RevisionProposal:
        """Drafted edits for the findings, and what no edit can fix."""


class UnavailableRevisionAgent(RevisionAgent):
    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def propose(self, data: RevisionInput, progress: Progress = lambda _: None) -> RevisionProposal:
        return RevisionProposal(unavailable=self.reason)


# ── where a passage is ────────────────────────────────────────

def locate(m: Manuscript, passage: str) -> Optional[PartRef]:
    """The paragraph that holds `passage` (or, failing that, its opening words)."""
    words = passage.split()
    probes = [passage, " ".join(words[:12])] if len(words) > 12 else [passage]
    candidates = [PartRef(part="abstract", paragraph=n) for n in range(1, len(parts.paragraph_texts(m.abstract)) + 1)]
    candidates += [PartRef(part=f"section:{i}", paragraph=n) for i, s in enumerate(m.sections)
                   for n in range(1, len(parts.paragraph_texts(s.content)) + 1)]
    for probe in probes:
        for ref in candidates:
            if occurs_in(probe, parts.read_part(m, ref)):
                return ref
    return None


def insert_marker(paragraph: str, passage: str, marker: str = CITE_TOKEN) -> str:
    """`paragraph` with `marker` right after `passage` (before its closing punctuation), else at its end."""
    text = paragraph.rstrip()
    found = " ".join(passage.split()).rstrip()
    at = " ".join(text.split()).find(found) if found else -1
    if at >= 0 and " ".join(text.split()) == text:  # single-spaced: positions agree
        end = at + len(found)
    else:
        end = len(text)
    if end and text[end - 1] in ".;:!?":
        end -= 1
    return text[:end].rstrip() + f" {marker}" + text[end:] + paragraph[len(text):]


WHOLE = 0  # `_occupied` paragraph value for "the whole part"


def _occupied(op: ContentOperation) -> Optional[tuple[str, int]]:
    """The text an edit works on: (part, paragraph), (part, WHOLE) — or None for a new section (no existing text)."""
    if op.op == "add_section":
        return None
    if op.op == "rewrite":
        return op.part, op.paragraph or WHOLE
    return op.part, -1  # a paragraph added to the part


def _conflicts(op: ContentOperation, taken: set[tuple[str, int]]) -> bool:
    """Two edits on the same text cannot both be applied: one paragraph once, and a whole part alone."""
    spot = _occupied(op)
    if spot is None:
        return False
    part, paragraph = spot
    same_part = {q for p, q in taken if p == part}
    if paragraph == WHOLE:
        return bool(same_part)
    return WHOLE in same_part or (paragraph > 0 and paragraph in same_part)


class Reviser(RevisionAgent):
    def __init__(self, planner: RevisionPlanner, editor: ContentEditor, assistant: ContentAssistant,
                 citations: CitationLookup, max_edits: int) -> None:
        self._planner = planner
        self._editor = editor
        self._assistant = assistant
        self._citations = citations
        self._max_edits = max_edits

    async def propose(self, data: RevisionInput, progress: Progress = lambda _: None) -> RevisionProposal:
        m = data.manuscript
        proposal = RevisionProposal()
        taken: set[tuple[str, int]] = set()
        council = 0

        # 1. the user's plagiarism decisions (deterministic: no planning)
        for finding in data.findings:
            choice = data.decisions.get(finding.id)
            if choice not in (REWRITE, CITE):
                continue
            ref = locate(m, finding.text)
            if ref is None:
                proposal.not_addressed.append(NotAddressed(
                    id=finding.id, problem=f"{finding.part}: similar to “{finding.source_title}”",
                    reason="The flagged passage is no longer in the paper as it was checked — nothing to change."))
                continue
            progress(f"Revision: drafting the “{choice}” decision for {finding.part}...")
            try:
                edit = await (self._rewrite_finding(m, finding, ref) if choice == REWRITE
                              else self._cite_finding(m, finding, ref))
            except ContentOpError as exc:
                proposal.not_addressed.append(NotAddressed(id=finding.id, problem=finding.part, reason=str(exc)))
                continue
            except Exception as exc:  # the model failed (quota, timeout): say so, don't lose the round
                logger.warning("Revision: the finding %s could not be drafted: %s", finding.id, exc)
                proposal.not_addressed.append(NotAddressed(
                    id=finding.id, problem=finding.part, reason=f"The model did not answer ({model_error(exc)})."))
                continue
            proposal.edits.append(edit.model_copy(update={"id": f"E{len(proposal.edits) + 1}"}))
            if (spot := _occupied(edit.operation)) is not None:
                taken.add(spot)

        # 2. the council's issues (planned by the LLM, drafted one by one)
        if data.issues:
            progress(f"Revision: planning edits for {len(data.issues)} issue(s) from the council...")
            try:
                answer, used = await self._planner.plan(m, data.issues, data.failed, self._max_edits)
            except Exception as exc:
                logger.warning("Revision: planning failed: %s", exc)
                reason = f"The revision model did not answer ({model_error(exc)})."
                if not proposal.edits:
                    proposal.unavailable = reason
                proposal.not_addressed.extend(NotAddressed(id=i.id, problem=i.problem, reason=reason)
                                              for i in data.issues)
                return proposal
            proposal.analysis = answer.analysis
            proposal.input_tokens, proposal.output_tokens = used.input_tokens, used.output_tokens
            known = {i.id: i for i in data.issues}
            covered: set[str] = set()
            failed: Optional[str] = None  # once the model fails (quota), no more calls this round
            for planned in answer.edits:
                ids = [i for i in dict.fromkeys(planned.issue_ids) if i in known and i not in covered]
                if not ids:
                    continue
                if council >= self._max_edits:
                    break
                if failed is not None:
                    proposal.not_addressed.extend(NotAddressed(id=i, problem=known[i].problem, reason=failed)
                                                  for i in ids)
                    covered.update(ids)
                    continue
                part = resolve_part(m, planned.part)
                if part is None:
                    proposal.not_addressed.extend(NotAddressed(
                        id=i, problem=known[i].problem,
                        reason=f"The plan named a part that is not in the paper (“{planned.part}”).") for i in ids)
                    covered.update(ids)
                    continue
                op = _operation(planned, part)
                if (why := too_large(m, op)) is not None:
                    proposal.not_addressed.extend(NotAddressed(id=i, problem=known[i].problem, reason=why) for i in ids)
                    covered.update(ids)
                    continue
                if _conflicts(op, taken):
                    for i in ids:
                        proposal.not_addressed.append(NotAddressed(
                            id=i, problem=known[i].problem,
                            reason="Its paragraph is already being edited in this round — review it after this round."))
                    covered.update(ids)
                    continue
                progress(f"Revision: drafting an edit for {', '.join(ids)}...")
                try:
                    _, drafted = await self._editor.apply(m, op)
                except (ContentOpError, PartNotFoundError) as exc:
                    logger.info("Revision edit for %s could not be drafted: %s", ids, exc)
                    for i in ids:
                        proposal.not_addressed.append(NotAddressed(
                            id=i, problem=known[i].problem, reason=f"No edit could be drafted ({exc})."))
                    covered.update(ids)
                    continue
                except Exception as exc:
                    logger.warning("Revision: drafting for %s failed: %s", ids, exc)
                    failed = f"The model did not answer while drafting ({model_error(exc)})."
                    proposal.not_addressed.extend(NotAddressed(id=i, problem=known[i].problem, reason=failed)
                                                  for i in ids)
                    covered.update(ids)
                    continue
                proposal.edits.append(_proposed(f"E{len(proposal.edits) + 1}", "council", ids,
                                                [f"{i}: {known[i].problem}" for i in ids], op, drafted,
                                                planned.rationale, paper_text(m)))
                if (spot := _occupied(op)) is not None:
                    taken.add(spot)
                council += 1
                covered.update(ids)
            for item in answer.not_addressed:
                if item.issue_id in known and item.issue_id not in covered:
                    proposal.not_addressed.append(NotAddressed(id=item.issue_id, problem=known[item.issue_id].problem,
                                                               reason=item.reason))
                    covered.add(item.issue_id)
            for i, issue in known.items():
                if i not in covered:
                    proposal.not_addressed.append(NotAddressed(
                        id=i, problem=issue.problem, reason="No edit was planned for it in this round."))
        return proposal

    async def _rewrite_finding(self, m: Manuscript, finding: SimilarityFinding, ref: PartRef) -> ProposedEdit:
        # Rewording someone else's sentence is still plagiarism: the passage is either removed (it only restates
        # the source) or written afresh from this paper's own work — never paraphrased.
        op = ContentOperation(op="rewrite", part=ref.part, paragraph=ref.paragraph, instruction=(
            f"This passage is {finding.score:.0%} similar to “{finding.source_title}” — its wording or idea comes "
            f"from that source: “{finding.text}”. Do NOT restate it in other words: a paraphrase is still "
            "plagiarism. If the passage only repeats the source and says nothing about this paper's own work, "
            "delete it and keep the paragraph reading smoothly. If it describes this paper's own work, write it "
            "afresh, stating only what this paper does, from the facts already in this paragraph. Leave the rest "
            "of the paragraph exactly as it is, with every number, term and citation."))
        _, drafted = await self._editor.apply(m, op)
        return _proposed("", "plagiarism", [finding.id], [f"{finding.part}: {finding.score:.0%} similar to "
                                                          f"“{finding.source_title}” — your choice: rewrite"],
                         op, drafted, "Removes the borrowed passage, or rewrites it from this paper's own work — "
                                      "without paraphrasing the source — as you chose.")

    async def _cite_finding(self, m: Manuscript, finding: SimilarityFinding, ref: PartRef) -> ProposedEdit:
        found = await self._citations.find(finding.source_title, finding.source_url)
        details = found.details if found else "; ".join(
            x for x in (f"Title: {finding.source_title}", f"URL: {finding.source_url}" if finding.source_url else "") if x)
        entry = await self._assistant.format_reference(details, [parts.reference_body(r) for r in m.references[:3]])
        if not entry.strip():
            raise ContentOpError(f"no bibliography entry could be made for “{finding.source_title}”")
        before = parts.read_part(m, ref)
        cited = found.title if found else finding.source_title
        warnings = [] if found else [
            "The source could not be identified on Semantic Scholar: its entry is built from the title"
            + (" and link" if finding.source_url else "") + " only — complete it before submitting."]
        if found and not same_title(found.title, finding.source_title):  # a web copy: cite the original paper
            warnings.append(f"The passage matched a web copy of this paper (“{finding.source_title}”"
                            + (f", {finding.source_url}" if finding.source_url else "")
                            + ") — the reference cites the original paper instead.")
        op = ContentOperation(op="rewrite", part=ref.part, paragraph=ref.paragraph,
                              instruction=f"Cite “{cited}” after the flagged passage")
        return ProposedEdit(
            id="", source="plagiarism", addresses=[finding.id],
            issues=[f"{finding.part}: {finding.score:.0%} similar to “{finding.source_title}” — your choice: cite"],
            title=f"Cited “{cited}” in {parts.label(m, ref)}", part=parts.label(m, ref),
            operation=op, before=before, after=insert_marker(before, finding.text), reference=entry.strip(),
            rationale="Adds the source to the references and cites it where its text is used, as you chose.",
            warnings=warnings,
        )


def resolve_part(m: Manuscript, part: str) -> Optional[str]:
    """The outline id the planner meant: 'section:2', but also '[section:2]', 'section:3.1 Data' or 'Results'
    (models sometimes name a section by its heading instead of its id). None when nothing matches."""
    text = part.strip().strip("[]").strip()
    text = re.sub(r"^(after|in|before)\s+", "", text, flags=re.I)
    low = text.casefold()
    if low in ("abstract", "the abstract"):
        return "abstract"
    match = re.fullmatch(r"section\s*:\s*(\d+)", low)
    if match:
        return f"section:{match.group(1)}" if int(match.group(1)) < len(m.sections) else None
    name = re.sub(r"^section\s*:?\s*", "", low).strip(" “”\"'")

    def bare(heading: str) -> str:
        return re.sub(r"^[\divxlc.\s]+(?=[a-z])", "", heading.casefold()).strip()  # drop "3.1 " / "II. "
    for index, s in enumerate(m.sections):
        if name in (s.heading.casefold(), s.source_heading.strip().casefold()) or bare(name) == bare(s.heading):
            return f"section:{index}"
    return None


GROUNDED = ("Use only what the paper states. Do not invent methods, settings, procedures, tests, statistics, "
            "p-values, results or numbers; where the paper lacks a detail the text needs, write a [TODO: ...] "
            "placeholder for the author instead.")
WHOLE_PART_LIMIT = 1200  # characters: a larger section is not rewritten in one edit (too much to review)


def _operation(planned: PlannedEdit, part: str) -> ContentOperation:
    op, paragraph, instruction = planned.op, planned.paragraph, planned.instruction
    if op == "add_paragraph" and part == "abstract":  # the abstract is one block: extend it instead
        op, paragraph = "rewrite", None
        instruction = f"Keep every sentence of the abstract as it is and add at its end: {instruction}"
    return ContentOperation(op=op, part=part, paragraph=paragraph, position="after", heading=planned.heading,
                            instruction=f"{instruction}\n\n{GROUNDED}")


def too_large(m: Manuscript, op: ContentOperation) -> Optional[str]:
    """Why a whole-section rewrite is refused (too much text to review as one edit), else None."""
    if op.op != "rewrite" or op.paragraph is not None or not op.part.startswith("section:"):
        return None
    section = m.sections[int(op.part.split(":")[1])]
    if len(section.content) <= WHOLE_PART_LIMIT:
        return None
    return (f"The plan rewrote the whole “{section.heading}” section — too much to review as one edit; "
            "a paragraph-level edit is needed (try again in the next round, or edit it yourself).")


_NUMBER = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*(?=(?:st|nd|rd|th)?(?!\w))")
# claims that need an analysis the paper must actually contain
_CLAIMS = ("statistically significant", "significance test", "t-test", "t test", "wilcoxon", "diebold", "p <",
           "p<", "p-value", "p value", "confidence interval", "standard deviation", "standard error", "bootstrap",
           "cross-validat", "grid search", "random search", "z-score", "percentile")


def paper_text(m: Manuscript) -> str:
    return "\n".join([m.title, m.abstract, " ".join(m.keywords), *(s.source_heading + "\n" + s.content
                                                                  for s in m.sections), *m.references])


def new_numbers(paper: str, after: str) -> list[str]:
    """Numbers in a drafted text that the paper does not contain — possibly invented by the model."""
    known = {n.replace(",", "") for n in _NUMBER.findall(paper)}
    return list(dict.fromkeys(n for n in _NUMBER.findall(re.sub(r"\[TODO[^\]]*\]", "", after)) if n.replace(",", "") not in known))


def new_claims(paper: str, after: str) -> list[str]:
    """Analysis claims (significance tests, intervals, tuning procedures) a drafted text makes that the paper does not."""
    text = re.sub(r"\[TODO[^\]]*\]", "", after).casefold().replace("\u2011", "-").replace("\u2010", "-")
    known = paper.casefold().replace("\u2011", "-").replace("\u2010", "-")
    return [c for c in _CLAIMS if c in text and c not in known]


def _proposed(edit_id: str, source: str, addresses: list[str], issues: list[str], op: ContentOperation,
              drafted: AppliedEdit, rationale: str, paper: str = "") -> ProposedEdit:
    warnings = list(drafted.warnings)
    if paper and (invented := new_numbers(paper, drafted.after)):
        warnings.append(f"Check the number(s) {', '.join(invented)}: they are not in your paper — the model may have "
                        "made them up. Reject the edit or correct them.")
    if paper and (claims := new_claims(paper, drafted.after)):
        warnings.append(f"Check the claim(s) “{'”, “'.join(claims)}”: your paper reports no such analysis — the model "
                        "may have made it up. Reject the edit unless you did it.")
    return ProposedEdit(id=edit_id, source=source, addresses=addresses, issues=issues, title=drafted.title,
                        part=drafted.part, operation=op, before=drafted.before, after=drafted.after,
                        rationale=rationale, warnings=warnings)
