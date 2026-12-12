"""
workspace.py — The workspace use cases, grouped
==================================================
One object that adapters (REST, WebSocket, a future orchestrator) receive;
each member is a focused service:

    sessions   create / list / rename / switch journal / delete / messages
    intake     upload or paste a paper → V1 (immutable original)
    runs       Formatting Agent runs (in the background): start → questions → answers → FORMATTED version
    versions   read / download / DOCX export / recompile edits → EDITED version
    workflow   the full workflow (in the background): stages → decisions → answers → FINAL version
    requirements  a paper's journal guidelines (text / web page / PDF) and approved requirement sets
    reviews    the LLM Council's reports on the paper's versions
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.agent import FormattingAgent
from app.config import RequirementsSettings
from app.db.repositories import AppRepository
from app.documents import DocumentProcessor
from app.formatting import DocumentConverter, LatexCompiler
from app.journals import JournalCatalog
from app.requirements.parser import GuidelineParser
from app.review import ReviewCouncil
from app.humanisation import Humaniser
from app.revision import RevisionAgent
from app.services.chat import ChatLog
from app.similarity import SimilarityEngine
from app.services.intake import DocumentIntakeService
from app.services.requirements import RequirementsService
from app.services.reviews import ReviewService
from app.services.run_events import RunEventBroker
from app.services.runs import FormattingRunService
from app.services.sessions import SessionService
from app.services.versions import VersionService
from app.services.workflow import WorkflowService
from app.validation import FormattingValidator
from app.versions import VersionStore
from app.workflow.factory import build_workflow_graph
from app.workflow.models import WorkflowOptions


@dataclass(frozen=True)
class Workspace:
    sessions: SessionService
    intake: DocumentIntakeService
    runs: FormattingRunService
    versions: VersionService
    workflow: WorkflowService
    requirements: RequirementsService
    reviews: ReviewService

    @classmethod
    def assemble(
        cls,
        repository: AppRepository,
        store: VersionStore,
        journals: JournalCatalog,
        documents: DocumentProcessor,
        agent: FormattingAgent,
        compiler: LatexCompiler,
        validator: FormattingValidator,
        converter: DocumentConverter,
        similarity: SimilarityEngine,
        checkpointer: Any,
        workflow_options: WorkflowOptions,
        guideline_parser: GuidelineParser,
        requirements_settings: RequirementsSettings,
        council: ReviewCouncil,
        reviser: RevisionAgent,
        humaniser: Humaniser,
        max_sessions_listed: int,
        default_session_title: str,
        revert_drop: float = 0.25,
    ) -> "Workspace":
        chat = ChatLog(repository)
        sessions = SessionService(repository, store, journals, chat, max_sessions_listed, default_session_title)
        events = RunEventBroker()  # one live stream per session, for chat and workflow runs
        runs = FormattingRunService(sessions, store, agent, chat, events=events, workflows=repository,
                                    requirements=repository)
        graph = build_workflow_graph(checkpointer, agent=agent, versions=store, journals=journals, compiler=compiler,
                                     validator=validator, similarity=similarity, ledger=repository,
                                     guideline_parser=guideline_parser, requirements=repository,
                                     council=council, reviews=repository, reviser=reviser, humaniser=humaniser,
                                     revert_drop=revert_drop)
        return cls(
            sessions=sessions,
            intake=DocumentIntakeService(sessions, journals, documents, store, chat),
            runs=runs,
            versions=VersionService(sessions, store, journals, documents, compiler, validator, converter, chat),
            workflow=WorkflowService(sessions, store, chat, graph, repository, repository, repository,
                                     runs, events,
                                     workflow_options),
            requirements=RequirementsService(sessions, repository, guideline_parser, requirements_settings),
            reviews=ReviewService(sessions, repository),
        )

    async def delete_session(self, session_id: str) -> None:
        """Stop the session's run (if any), then delete the session and its files."""
        await self.sessions.get(session_id)
        await self.workflow.cancel(session_id)
        await self.runs.cancel(session_id)
        await self.sessions.delete(session_id)

    async def recover(self) -> None:
        """Startup: chat runs a restart interrupted are marked so; workflow runs continue from their checkpoint."""
        await self.runs.recover_interrupted()
        await self.workflow.recover()

    async def aclose(self) -> None:
        """Shutdown: stop runs in progress (chat runs are marked interrupted; workflows resume at startup)."""
        await self.workflow.aclose()
        await self.runs.aclose()
