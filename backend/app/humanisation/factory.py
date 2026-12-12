"""
factory.py — The humanisation pass from configuration (settings.humanisation)
================================================================================
With the pass turned off or its model's API key missing, the Humanisation
stage records that it could not run. Without an embedding model (or its
key) the meaning similarity is not measured; the deterministic checks
(tokens, numbers, length) still apply.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import EmbeddingModel, Settings
from app.humanisation.humaniser import Humaniser, StyleHumaniser, StyleRules, UnavailableHumaniser
from app.humanisation.meaning import EmbeddingMeaningCheck, MeaningCheck, NoMeaningCheck
from app.humanisation.rewriter import LLMStyleRewriter
from app.llm import LLMGenerationConfig
from app.llm.factory import create_llm_provider

logger = logging.getLogger(__name__)


def _embeddings(model: EmbeddingModel, api_key: str) -> Any:
    if model.provider == "gemini":
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return GoogleGenerativeAIEmbeddings(model=model.model, google_api_key=api_key)
    if model.provider == "openai":
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(model=model.model, api_key=api_key)
    raise ValueError(f"No embedding models for provider '{model.provider}'")


def build_meaning_check(settings: Settings) -> MeaningCheck:
    model = settings.humanisation.embedding
    key = settings.llm_api_key(model.provider) if model else None
    if model is None or not key:
        logger.info("Humanisation: no embedding model — meaning similarity is not measured")
        return NoMeaningCheck()
    try:
        return EmbeddingMeaningCheck(_embeddings(model, key))
    except Exception as exc:  # a missing package or a bad model name must not stop the backend
        logger.warning("Humanisation: embedding model unavailable (%s) — meaning similarity is not measured", exc)
        return NoMeaningCheck()


def build_humaniser(settings: Settings) -> Humaniser:
    config = settings.humanisation
    if not config.enabled:
        return UnavailableHumaniser("The humanisation pass is turned off (HUMANISATION__ENABLED=false).")
    key = settings.llm_api_key(config.model.provider)
    if not key:
        return UnavailableHumaniser(
            f"The humanisation model needs {config.model.provider.upper()}_API_KEY in backend/.env.")
    provider = create_llm_provider(config.model.provider, api_key=key, model=config.model.model,
                                   gen=LLMGenerationConfig(temperature=config.temperature, max_tokens=config.max_tokens,
                                                           timeout_seconds=config.timeout_seconds,
                                                           max_retries=config.max_retries))
    logger.info("Humanisation: %s", provider.describe())
    rules = StyleRules(min_words=config.min_words, min_similarity=config.min_similarity,
                       max_attempts=config.max_attempts, max_paragraphs=config.max_paragraphs,
                       length_low=config.length_low, length_high=config.length_high,
                       min_change=config.min_change, ease_tolerance=config.ease_tolerance)
    return StyleHumaniser(LLMStyleRewriter(provider), build_meaning_check(settings), rules)
