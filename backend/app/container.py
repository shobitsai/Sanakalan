"""
container.py — Composition Root
==================================
The ONE place where concrete implementations are chosen and wired
together from configuration. Everything else depends on abstractions.

The container is framework-independent: the FastAPI app holds one in
`app.state.container`, and a future workflow orchestrator (or a test,
or a CLI) can build its own with `await Container.build(settings)` and
use the Formatting Agent / Workspace services without any HTTP layer.
"""

from __future__ import annotations

import logging
from contextlib import AsyncExitStack
from dataclasses import dataclass, field

from app.agent import FormattingAgent
from app.agent.factory import build_checkpointer, build_formatting_agent
from app.config import Settings
from app.db.repositories import AppRepository
from app.db.factory import build_repository
from app.documents import DocumentProcessor
from app.documents.factory import build_document_processor
from app.formatting import DocumentConverter, DocumentRenderer, LatexCompiler
from app.formatting.factory import build_compiler, build_converter, build_renderer
from app.journals import JournalCatalog
from app.journals.factory import build_journal_catalog
from app.llm import AbstractLLMProvider, build_fast_provider, build_llm_provider
from app.requirements.parser import LLMGuidelineParser
from app.services.workspace import Workspace
from app.similarity import SimilarityEngine
from app.similarity.factory import build_similarity_engine
from app.review.factory import build_review_council
from app.humanisation.factory import build_humaniser
from app.revision.factory import build_revision_agent
from app.storage.base import BaseArtifactStorage
from app.storage.factory import build_storage
from app.validation import FormattingValidator
from app.validation.factory import build_validator
from app.versions import VersionStore
from app.workflow.factory import default_options

logger = logging.getLogger(__name__)


@dataclass
class Container:
    """Fully wired application services."""

    settings: Settings
    storage: BaseArtifactStorage
    repository: AppRepository
    llm_provider: AbstractLLMProvider  # reasoning jobs
    fast_llm_provider: AbstractLLMProvider  # quick, small jobs
    journals: JournalCatalog
    documents: DocumentProcessor
    renderer: DocumentRenderer
    compiler: LatexCompiler
    converter: DocumentConverter
    validator: FormattingValidator
    similarity: SimilarityEngine
    versions: VersionStore
    agent: FormattingAgent
    workspace: Workspace
    _resources: AsyncExitStack = field(repr=False)

    @classmethod
    async def build(cls, settings: Settings) -> "Container":
        """Build every component from configuration and open connections."""
        resources = AsyncExitStack()
        try:
            llm_provider = build_llm_provider(settings)  # reasoning jobs: reading guidelines
            fast_llm = build_fast_provider(settings) or llm_provider  # quick jobs: uploads, chat edits
            storage = build_storage(settings)
            await storage.prepare([settings.storage.buckets.papers, settings.storage.buckets.outputs])
            repository = build_repository(settings)
            await repository.initialize()
            resources.push_async_callback(repository.close)

            journals = build_journal_catalog(settings)
            documents = build_document_processor(settings, fast_llm)
            renderer, compiler = build_renderer(settings), build_compiler(settings)
            validator = build_validator(settings)
            versions = VersionStore(repository, storage, settings.storage.buckets.papers,
                                    settings.storage.buckets.outputs)
            checkpointer = await build_checkpointer(settings, resources)  # agent and workflow threads
            agent = build_formatting_agent(settings, checkpointer, fast_llm, journals, renderer, compiler, validator)
            converter = build_converter(settings)
            similarity = build_similarity_engine(settings)
            workspace = Workspace.assemble(
                repository=repository, store=versions, journals=journals, documents=documents,
                agent=agent, compiler=compiler, validator=validator, converter=converter,
                similarity=similarity, checkpointer=checkpointer, workflow_options=default_options(settings),
                guideline_parser=LLMGuidelineParser(llm_provider, settings.requirements.parse_chunk_chars,
                                                    settings.requirements.parse_max_chunks),
                requirements_settings=settings.requirements,
                council=build_review_council(settings),
                reviser=build_revision_agent(settings),
                humaniser=build_humaniser(settings),
                revert_drop=settings.revision.revert_drop,
                max_sessions_listed=settings.workspace.max_sessions_listed,
                default_session_title=settings.workspace.default_session_title,
            )
            await workspace.recover()
            resources.push_async_callback(workspace.aclose)  # before the DB closes (LIFO)
        except BaseException:
            await resources.aclose()
            raise

        logger.info(
            "Container ready: storage=%s db=%s llm=%s fast=%s compiler=%s checkpointer=%s journals=%d",
            settings.storage.backend, settings.database.backend, llm_provider.describe(), fast_llm.describe(),
            settings.compiler.backend, settings.agent.checkpointer, len(journals.list_journals()),
        )
        return cls(
            settings=settings, storage=storage, repository=repository, llm_provider=llm_provider, fast_llm_provider=fast_llm,
            journals=journals, documents=documents, renderer=renderer, compiler=compiler,
            converter=converter, validator=validator, similarity=similarity, versions=versions,
            agent=agent, workspace=workspace, _resources=resources,
        )

    async def aclose(self) -> None:
        """Release external resources (DB pool, checkpointer connection, ...)."""
        await self._resources.aclose()
