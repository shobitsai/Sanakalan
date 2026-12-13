"""Shared pytest fixtures."""

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import AgentDependencies, FormattingAgent
from app.config import JournalSettings, RenderingSettings, Settings, ValidationSettings, get_settings
from app.formatting.rendering.latex.renderer import LatexRenderer
from app.journals.catalog import JournalCatalog
from app.journals.repository import YamlJournalProfileRepository
from app.validation import FormattingValidator, default_checks
from tests.stubs import FakeAssistant, FakeCompiler, FakeInterpreter

# Unit tests use fake (tiny) PDFs; PDF-measured checks run in the integration suites
TEXT_ONLY_VALIDATION = ValidationSettings(
    disabled_checks=["content.preserved", "layout.font_size", "layout.columns", "layout.paper_size"]
)

# Every env var the Settings object can read — cleared so the developer's
# shell or backend/.env never leaks into a test.
_SETTINGS_ENV_VARS = [
    "GROQ_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
    "DATABASE_URL", "MINIO_ACCESS_KEY", "MINIO_SECRET_KEY",
    "SEMANTIC_SCHOLAR_API_KEY", "PLAGIARISM__SEMANTIC_SCHOLAR_API_KEY",
]


# Tests run without PostgreSQL / MinIO unless they select them explicitly
_IN_PROCESS_BACKENDS = {"DATABASE__BACKEND": "memory", "STORAGE__BACKEND": "local", "AGENT__CHECKPOINTER": "memory"}


@pytest.fixture
def clean_env(monkeypatch):
    """Remove secrets and any GROUP__FIELD overrides from the environment."""
    import os

    for name in _SETTINGS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    for name in list(os.environ):
        if "__" in name and name.split("__")[0].lower() in Settings.model_fields:
            monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


@pytest.fixture
def make_settings(clean_env):
    """Build Settings from explicit env vars only (no .env file)."""

    def _make(**env: str) -> Settings:
        env = {**_IN_PROCESS_BACKENDS, **env}  # hermetic unless a test asks for a real backend
        for key, value in env.items():
            clean_env.setenv(key, value)
        return Settings(_env_file=None)

    return _make


@pytest.fixture(scope="session")
def catalog() -> JournalCatalog:
    """The journal profiles shipped with the app."""
    return JournalCatalog(YamlJournalProfileRepository(JournalSettings().resolved_profiles_dir), "generic")


@pytest.fixture
def make_agent(catalog):
    """A Formatting Agent wired with fakes (no LLM, no TeX)."""

    def _make(interpreter=None, assistant=None, compiler=None, max_fix_rounds=2, checkpointer=None, max_content_edits=8):
        deps = AgentDependencies(
            journals=catalog,
            renderer=LatexRenderer(RenderingSettings().resolved_templates_dir),
            compiler=compiler or FakeCompiler(),
            validator=FormattingValidator(default_checks(), TEXT_ONLY_VALIDATION),
            interpreter=interpreter or FakeInterpreter(),
            assistant=assistant or FakeAssistant(),
            max_fix_rounds=max_fix_rounds,
            max_content_edits=max_content_edits,
        )
        return FormattingAgent(deps, checkpointer or InMemorySaver())

    return _make


@pytest.fixture
def make_workspace(tmp_path, make_agent, catalog):
    """All workspace services over memory + local storage, with a fake agent/compiler/converter."""
    from app.db.memory import InMemoryRepository
    from app.documents.extraction.registry import ExtractorRegistry, default_extractors
    from app.documents.processor import DocumentProcessor
    from app.documents.structuring.assembler import ManuscriptAssembler
    from app.documents.structuring.heuristic import HeuristicSectionDetector
    from app.services.workspace import Workspace
    from app.similarity.adapters import UnavailableSimilarityEngine
    from app.storage.local_storage import LocalArtifactStorage
    from app.versions import VersionStore
    from app.workflow.models import WorkflowOptions
    from app.config import RequirementsSettings
    from app.review import UnavailableReviewCouncil
    from app.humanisation import UnavailableHumaniser
    from app.revision import UnavailableRevisionAgent
    from tests.stubs import FakeConverter, FakeGuidelineParser

    def _make(compiler=None, repository=None, storage=None, converter=None, interpreter=None, similarity=None,
              workflow_options=None, checkpointer=None, guideline_parser=None, council=None, reviser=None,
              humaniser=None):
        repository = repository or InMemoryRepository()
        storage = storage or LocalArtifactStorage(tmp_path / "storage")
        compiler = compiler or FakeCompiler()
        return Workspace.assemble(
            repository=repository,
            store=VersionStore(repository, storage, "papers", "outputs"),
            journals=catalog,
            documents=DocumentProcessor(ExtractorRegistry(default_extractors(), [".txt", ".md"]),
                                        HeuristicSectionDetector(), ManuscriptAssembler(), 10**6),
            agent=make_agent(compiler=compiler, interpreter=interpreter),
            compiler=compiler,
            validator=FormattingValidator(default_checks(), TEXT_ONLY_VALIDATION),
            converter=converter or FakeConverter(),
            similarity=similarity or UnavailableSimilarityEngine(),
            checkpointer=checkpointer or InMemorySaver(),
            workflow_options=workflow_options or WorkflowOptions(),
            guideline_parser=guideline_parser or FakeGuidelineParser(),
            requirements_settings=RequirementsSettings(),
            council=council or UnavailableReviewCouncil("No reviewer models in tests."),
            reviser=reviser or UnavailableRevisionAgent("No revision model in tests."),
            humaniser=humaniser or UnavailableHumaniser("No style model in tests."),
            max_sessions_listed=50,
            default_session_title="Untitled paper",
        )

    return _make
