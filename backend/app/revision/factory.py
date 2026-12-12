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
from app.llm.factory import create_llm_provider
from app.revision.citations import NoCitationLookup, SemanticScholarLookup
from app.revision.planner import LLMRevisionPlanner
from app.revision.reviser import Reviser, RevisionAgent, UnavailableRevisionAgent

logger = logging.getLogger(__name__)


def build_revision_agent(settings: Settings) -> RevisionAgent:
    config = settings.revision
    if not config.enabled:
        return UnavailableRevisionAgent("The Revision Agent is turned off (REVISION__ENABLED=false).")
    key = settings.llm_api_key(config.model.provider)
    if not key:
        return UnavailableRevisionAgent(
            f"The Revision Agent's model needs {config.model.provider.upper()}_API_KEY in backend/.env.")
    provider = create_llm_provider(config.model.provider, api_key=key, model=config.model.model,
                                   gen=LLMGenerationConfig(temperature=config.temperature, max_tokens=config.max_tokens,
                                                           timeout_seconds=config.timeout_seconds,
                                                           max_retries=config.max_retries))
    assistant = LLMContentAssistant(provider)
    citations = SemanticScholarLookup(config.semantic_scholar_url) if config.citation_lookup else NoCitationLookup()
    logger.info("Revision Agent: %s", provider.describe())
    return Reviser(LLMRevisionPlanner(provider, config.max_paper_chars), ContentEditor(assistant, config.context_chars),
                   assistant, citations, config.max_edits)
