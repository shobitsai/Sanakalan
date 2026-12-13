"""
factory.py — The Revision Agent from configuration (settings.revision)
=========================================================================
With the agent turned off or its model's API key missing, the Revision
stage records that it could not run (the workflow carries on unchanged).
"""

from __future__ import annotations

import logging

from app.agent.assistant import LLMContentAssistant
from app.agent.content_ops import ContentEditor
from app.config import Settings
from app.llm import LLMGenerationConfig
from app.llm.factory import build_fast_provider, build_model_chain
from app.revision.citations import NoCitationLookup, SemanticScholarLookup
from app.revision.planner import LLMRevisionPlanner
from app.revision.reviser import Reviser, RevisionAgent, UnavailableRevisionAgent

logger = logging.getLogger(__name__)


def build_revision_agent(settings: Settings) -> RevisionAgent:
    config = settings.revision
    if not config.enabled:
        return UnavailableRevisionAgent("The Revision Agent is turned off (REVISION__ENABLED=false).")
    provider = build_model_chain(settings, config.model.provider, config.model.model,
                                 LLMGenerationConfig(temperature=config.temperature, max_tokens=config.max_tokens,
                                                     timeout_seconds=config.timeout_seconds,
                                                     max_retries=config.max_retries))
    if provider is None:
        return UnavailableRevisionAgent(
            f"The Revision Agent's model needs {config.model.provider.upper()}_API_KEY "
            "(or a backup provider's key) in backend/.env.")
    # planning which edits to make needs thought; drafting each edit is a quick job for the fast model
    assistant = LLMContentAssistant(build_fast_provider(settings, LLMGenerationConfig(
        temperature=config.temperature, max_tokens=config.max_tokens, timeout_seconds=config.timeout_seconds,
        max_retries=config.max_retries)) or provider)
    key = settings.semantic_scholar_api_key.get_secret_value() if settings.semantic_scholar_api_key else None
    citations = (SemanticScholarLookup(config.semantic_scholar_url, api_key=key) if config.citation_lookup
                 else NoCitationLookup())
    logger.info("Revision Agent: plans with %s; drafts with %s", provider.describe(), assistant.describe())
    return Reviser(LLMRevisionPlanner(provider, config.max_paper_chars), ContentEditor(assistant, config.context_chars),
                   assistant, citations, config.max_edits)
