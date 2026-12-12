"""
factory.py — The council from configuration (settings.review)
================================================================
Reviewer models whose provider has no API key are skipped; with none left
(or the council turned off) the workflow records the review as not run.
"""

from __future__ import annotations

import logging

from app.config import ReviewerModel, Settings
from app.llm import AbstractLLMProvider, LLMGenerationConfig
from app.llm.factory import create_llm_provider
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
        key = settings.llm_api_key(spec.provider)
        if not key:
            logger.warning("Council: %s (%s) skipped — %s_API_KEY is not set",
                           spec.model, spec.provider, spec.provider.upper())
            return None
        return create_llm_provider(spec.provider, api_key=key, model=spec.model, gen=gen)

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
