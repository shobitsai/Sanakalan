"""
factory.py — The council from configuration (settings.review)
================================================================
Each reviewer is backed up by its own `backups` (e.g. Muse Ember), then by the
other providers (settings.llm.fallbacks);
reviewers with no key in their chain are skipped; with none left
(or the council turned off) the workflow records the review as not run.
"""

from __future__ import annotations

import logging

from app.config import ReviewerModel, Settings
from app.llm import AbstractLLMProvider, LLMGenerationConfig
from app.llm.factory import build_model_chain
from app.review.council import (
    CouncilMember, CouncilSettings, LLMReviewCouncil, ReviewCouncil, UnavailableReviewCouncil,
)

logger = logging.getLogger(__name__)


def build_review_council(settings: Settings) -> ReviewCouncil:
    config = settings.review
    if not config.enabled:
        return UnavailableReviewCouncil("The LLM Council is turned off (REVIEW__ENABLED=false).", config.pass_score)
    gen = LLMGenerationConfig(temperature=config.temperature, max_tokens=config.max_tokens,
                              timeout_seconds=config.timeout_seconds, max_retries=config.max_retries)

    def build(spec: ReviewerModel) -> AbstractLLMProvider | None:
        chain = build_model_chain(settings, spec.provider, spec.model, gen,
                                  backups=[(b.provider, b.model) for b in spec.backups])
        if chain is None:
            logger.warning("Council: %s (%s) skipped — no API key for it or its backups", spec.model, spec.provider)
        return chain

    reviewers = [CouncilMember(provider, spec.max_paper_chars)
                 for spec in config.reviewers if (provider := build(spec)) is not None]
    if not reviewers:
        return UnavailableReviewCouncil("No reviewer model has an API key configured.", config.pass_score)
    synthesizer = (build(config.synthesizer) if config.synthesizer else None) or reviewers[0].provider
    logger.info("LLM Council: reviewers %s; synthesis by %s",
                ", ".join(r.provider.describe() for r in reviewers), synthesizer.describe())
    return LLMReviewCouncil(reviewers, synthesizer, CouncilSettings(
        min_reviewers=config.min_reviewers, cross_review=config.cross_review, pass_score=config.pass_score,
        disagreement_spread=config.disagreement_spread, max_paper_chars=config.max_paper_chars,
        token_budget=config.token_budget,
    ))
