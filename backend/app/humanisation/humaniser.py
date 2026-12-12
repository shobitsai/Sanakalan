"""
humaniser.py — The opt-in readability pass (Phase 6)
=======================================================
For the abstract and each section, in order:

    1. choose the paragraphs worth rewriting (prose of some length — not
       tables, captions or mostly-LaTeX paragraphs) and lock their citations,
       math and LaTeX as tokens (protect.py)
    2. one rewrite call for the section's paragraphs
    3. per paragraph: tokens restored exactly, numbers unchanged, length close
       to the original, meaning similarity ≥ threshold (embeddings)
    4. paragraphs that failed get ONE more attempt, told what went wrong;
       failing again, the original is kept (and the user is told why)

Nothing is applied here: the proposal is reviewed section by section
(HITL-5), and apply.py places the accepted rewrites.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Optional

from app.agent import content_parts as parts
from app.agent.content_parts import PartNotFoundError, PartRef
from app.documents import Manuscript
from app.humanisation.checks import length_problem, numbers_changed, reading_ease, skip_reason, word_change
from app.humanisation.meaning import MeaningCheck
from app.humanisation.models import HumanisationProposal, ParagraphChange, PartChange
from app.humanisation.protect import Protected, TokenError, protect, restore
from app.humanisation.rewriter import StyleRewriter
from app.revision.reviser import model_error

logger = logging.getLogger(__name__)

Progress = Callable[[str], None]


@dataclass(frozen=True)
class StyleRules:
    min_words: int = 25  # shorter paragraphs are left alone
    min_similarity: float = 0.88  # meaning similarity a rewrite must reach
    max_attempts: int = 2  # per paragraph; then the original is kept
    max_paragraphs: int = 40  # per run (cost bound); later paragraphs are left alone
    length_low: float = 0.6  # rewrite length / original length
    length_high: float = 1.3
    min_change: float = 0.05  # share of words a rewrite must change to be offered (less: "already reads well")
    ease_tolerance: float = 2.0  # a rewrite may not lower the reading ease by more than this


class Humaniser(ABC):
    @abstractmethod
    async def propose(self, manuscript: Manuscript, progress: Progress = lambda _: None) -> HumanisationProposal:
        """Checked rewrites, by part — nothing is applied."""


class UnavailableHumaniser(Humaniser):
    def __init__(self, reason: str) -> None:
        self.reason = reason

    async def propose(self, manuscript: Manuscript, progress: Progress = lambda _: None) -> HumanisationProposal:
        return HumanisationProposal(unavailable=self.reason)


def _paragraphs(m: Manuscript, part: str) -> list[str]:
    """Every paragraph of a part, by number (1-based, as content_parts addresses them)."""
    found, n = [], 1
    while True:
        try:
            found.append(parts.read_part(m, PartRef(part=part, paragraph=n)))
        except PartNotFoundError:
            return found
        n += 1


def _targets(m: Manuscript) -> list[tuple[str, str]]:
    found = [("abstract", "the abstract")] if m.abstract.strip() else []
    return found + [(f"section:{i}", parts.section_label(m, i)) for i, s in enumerate(m.sections) if s.content.strip()]


class StyleHumaniser(Humaniser):
    def __init__(self, rewriter: StyleRewriter, meaning: MeaningCheck, rules: StyleRules = StyleRules()) -> None:
        self._rewriter = rewriter
        self._meaning = meaning
        self._rules = rules

    async def propose(self, manuscript: Manuscript, progress: Progress = lambda _: None) -> HumanisationProposal:
        proposal = HumanisationProposal()
        budget = self._rules.max_paragraphs
        failure: Optional[str] = None  # once the model fails (quota), no more calls this run
        for part, label in _targets(manuscript):
            change = PartChange(part=part, label=label)
            chosen: dict[int, Protected] = {}
            for n, paragraph in enumerate(_paragraphs(manuscript, part), start=1):
                try:
                    locked = protect(paragraph)
                except TokenError as exc:
                    change.skipped.append(f"¶{n}: {exc}")
                    continue
                why = skip_reason(paragraph, locked.prose_only, self._rules.min_words)
                if why is None and budget <= 0:
                    why = f"beyond this run's limit of {self._rules.max_paragraphs} paragraphs"
                if why:
                    change.skipped.append(f"¶{n}: {why}")
                    continue
                chosen[n] = locked
                budget -= 1
            if chosen:
                originals = {n: _paragraphs(manuscript, part)[n - 1] for n in chosen}
                if failure:
                    change.paragraphs = [ParagraphChange(number=n, before=t, after=t, kept=failure)
                                         for n, t in originals.items()]
                else:
                    progress(f"Humanisation: rewriting {len(chosen)} paragraph(s) of {label}...")
                    change.paragraphs, failure = await self._rewrite(label, chosen, originals,
                                                                     manuscript.content_format, proposal)
            if change.paragraphs or change.skipped:
                proposal.parts.append(change)
        if failure and not proposal.changed_parts():
            proposal.unavailable = failure
        return proposal

    async def _rewrite(self, label: str, chosen: dict[int, Protected], originals: dict[int, str],
                       content_format: str, proposal: HumanisationProposal
                       ) -> tuple[list[ParagraphChange], Optional[str]]:
        pending = dict(chosen)
        feedback: dict[int, str] = {}
        done: dict[int, ParagraphChange] = {}
        failure: Optional[str] = None
        for attempt in range(1, self._rules.max_attempts + 1):
            if not pending:
                break
            try:
                answer, used = await self._rewriter.rewrite(label, {n: p.text for n, p in pending.items()},
                                                            {n: feedback[n] for n in pending if n in feedback},
                                                            content_format)
            except Exception as exc:  # quota, timeout, unreadable answer: keep the originals, say why
                logger.warning("Humanisation: rewriting %s failed: %s", label, exc)
                failure = f"The style model did not answer ({model_error(exc)})."
                break
            proposal.input_tokens += used.input_tokens
            proposal.output_tokens += used.output_tokens
            candidates: dict[int, str] = {}
            for n, locked in pending.items():
                original = originals[n]
                text = answer.get(n)
                if text is None:
                    feedback[n] = "the paragraph was not returned"
                    continue
                try:
                    restored = restore(" ".join(text.split()) if "\n\n" in text else text.strip(), locked)
                except TokenError as exc:
                    feedback[n] = f"tokens: {exc}"
                    continue
                problem = numbers_changed(original, restored) or length_problem(
                    original, restored, self._rules.length_low, self._rules.length_high)
                if problem:
                    feedback[n] = problem
                    continue
                candidates[n] = restored
            measured = await self._similarities([(originals[n], t) for n, t in candidates.items()])
            for (n, text), similarity in zip(candidates.items(), measured):
                if similarity is not None and similarity < self._rules.min_similarity:
                    feedback[n] = (f"the meaning drifted (similarity {similarity:.3f}, at least "
                                   f"{self._rules.min_similarity:.2f} needed)")
                    continue
                if word_change(originals[n], text) < self._rules.min_change:  # not worth the author's review
                    done[n] = ParagraphChange(number=n, before=originals[n], after=originals[n], attempts=attempt)
                    pending.pop(n)
                    continue
                ease_before, ease_after = reading_ease(originals[n]), reading_ease(text)
                if ease_before is not None and ease_after is not None and \
                        ease_after < ease_before - self._rules.ease_tolerance:
                    feedback[n] = (f"it became harder to read (reading ease {ease_before:.0f} → {ease_after:.0f}): "
                                   "use shorter sentences and plainer words, or return the paragraph unchanged")
                    continue
                done[n] = ParagraphChange(number=n, before=originals[n], after=text, similarity=similarity,
                                          attempts=attempt, ease_before=ease_before, ease_after=ease_after)
                pending.pop(n)
        for n in pending:
            reason = failure or f"Kept your text — the rewrite failed the checks twice ({feedback.get(n, 'no answer')})."
            done[n] = ParagraphChange(number=n, before=originals[n], after=originals[n], kept=reason,
                                      attempts=self._rules.max_attempts)
        return [done[n] for n in sorted(done)], failure

    async def _similarities(self, pairs: list[tuple[str, str]]) -> list[Optional[float]]:
        try:
            return await self._meaning.similarities(pairs)
        except Exception as exc:  # the embedding model failed: the other checks still hold
            logger.warning("Humanisation: meaning check failed: %s", exc)
            return [None] * len(pairs)
