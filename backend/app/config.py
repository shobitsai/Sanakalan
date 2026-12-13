"""
config.py — Single Source of Application Configuration
=========================================================
All configurable values of the backend live in this one file.

Two kinds of settings are kept deliberately separate:

1. SECRETS (API keys, database URL, storage credentials)
   → read ONLY from `backend/.env` or real environment variables.
   → no secret defaults are ever committed to code.

2. APPLICATION CONFIGURATION (provider choice, models, timeouts, paths,
   backends, limits, CORS, ...)
   → defaults are defined here, grouped by concern.
   → any value can be overridden per environment WITHOUT code changes
     using the nested form ``GROUP__FIELD=value``, e.g.::

         LLM__PROVIDER=openai
         COMPILER__BACKEND=remote
         APP__CORS_ORIGINS='["http://localhost:3000"]'

Every other module receives configuration through ``get_settings()`` or
by injection (see app/container.py) — nothing else in the codebase should
call ``os.environ`` or hard-code these values.

The defaults describe the integrated stack: PostgreSQL (sessions, versions,
paused runs), MinIO (every stored file) and the LaTeX compiler service —
`docker compose up` provides all three. Tests and quick experiments switch
to the in-process backends explicitly (DATABASE__BACKEND=memory,
STORAGE__BACKEND=local, AGENT__CHECKPOINTER=memory).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Optional

from pydantic import AliasChoices, BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# backend/ directory — used to resolve .env and relative paths no matter
# which working directory the server is started from.
BACKEND_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = BACKEND_DIR / ".env"

LLMProviderName = Literal["groq", "openai", "anthropic", "gemini", "openrouter", "claude_code"]


# ════════════════════════════════════════════════════════════
# Application configuration groups (non-secret)
# ════════════════════════════════════════════════════════════


class AppSettings(BaseModel):
    """General service settings."""

    name: str = "Sankalan Formatting Agent"
    description: str = "Formatting Agent of Sankalan 2.0 — journal-aware paper formatting"
    version: str = "2.0.0"
    environment: Literal["development", "staging", "production"] = "development"
    api_prefix: str = "/api"
    ws_prefix: str = "/ws"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: str = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )


class ProviderModels(BaseModel):
    """Default model identifier per LLM provider."""

    groq: str = "openai/gpt-oss-120b"
    openai: str = "gpt-4o-mini"
    anthropic: str = "claude-sonnet-5-5"
    gemini: str = "gemini-3.5-flash"  # 2.5 is no longer offered to new keys
    openrouter: str = "nvidia/nemotron-3.5-super-vl:free"  # the free Nemotron with tools + structured output
    claude_code: str = "sonnet"  # an alias the Claude Code CLI resolves (sonnet | haiku | opus) or a full name


class FastModel(BaseModel):
    """The fast model for quick, small jobs (chat edits, drafting an edit, style rewrites, reading uploads)."""

    provider: LLMProviderName = "gemini"
    model: str = "gemini-3.5-flash-lite"
    fallbacks: list[LLMProviderName] = Field(default_factory=lambda: ["openrouter", "groq"])
    reasoning_effort: Optional[Literal["off", "low", "medium", "high"]] = "off"  # small edits need no thinking


class ClaudeCodeSettings(BaseModel):
    """Claude through the local Claude Code CLI (`claude -p`) — for local testing, off unless enabled.

    Uses the CLI's own login (your Claude plan), so no API key; not for reported metrics (the model
    version and limits are the plan's). Turn on with LLM__CLAUDE_CODE__ENABLED=true and pick it with
    LLM__PROVIDER=claude_code / LLM__FAST__PROVIDER=claude_code.
    """

    enabled: bool = False
    command: str = "claude"  # or a full path to claude(.exe / .cmd)


class LLMSettings(BaseModel):
    """LLM provider selection and generation parameters.

    Two teams: the main (reasoning) model for jobs that need thought — reviews, revision planning,
    reading guidelines — and `fast` for quick, small edits. Each is backed up by other providers.
    """

    provider: LLMProviderName = "openrouter"
    models: ProviderModels = Field(default_factory=ProviderModels)
    # every model in the app is backed up by these providers' default models, in order, when it fails
    # (quota, rate limit, overload, timeout); providers without an API key are left out
    fallbacks: list[LLMProviderName] = Field(default_factory=lambda: ["gemini", "groq"])
    chain_timeout_seconds: int = 90  # in a chain, give up on a model sooner and hand over
    chain_max_retries: int = 1
    # how much the reasoning model (Nemotron) may think first: off | low | medium | high. Thinking shares the
    # output allowance — an empty answer is handed to the next model in the chain.
    reasoning_effort: Optional[Literal["off", "low", "medium", "high"]] = "medium"
    fast: FastModel = Field(default_factory=FastModel)
    claude_code: ClaudeCodeSettings = Field(default_factory=ClaudeCodeSettings)
    temperature: float = 0.1
    max_tokens: int = 4096
    request_timeout_seconds: int = 120
    max_retries: int = 2


class DatabaseSettings(BaseModel):
    """Persistence backend. The connection URL itself is a secret (.env)."""

    backend: Literal["memory", "postgres"] = "postgres"  # memory: tests / throwaway runs
    pool_min_size: int = 1
    pool_max_size: int = 10
    # refuse to start unless the database is at the migration revision the code expects
    verify_schema: bool = True


class StorageBuckets(BaseModel):
    """Logical bucket names for artifacts."""

    papers: str = "papers"    # immutable original uploads (V1)
    outputs: str = "outputs"  # generated versions: .tex / .pdf / .docx


class StorageSettings(BaseModel):
    """Artifact storage backend. Credentials are secrets (.env)."""

    backend: Literal["local", "minio"] = "minio"  # every file → MinIO; local: tests / offline only
    local_path: str = "storage"  # relative paths resolve against backend/
    minio_endpoint: str = "127.0.0.1:9000"  # IPv4 on purpose: compose binds host ports to 127.0.0.1
    minio_secure: bool = False
    minio_region: str = "us-east-1"
    buckets: StorageBuckets = Field(default_factory=StorageBuckets)

    @property
    def resolved_local_path(self) -> Path:
        path = Path(self.local_path)
        return path if path.is_absolute() else BACKEND_DIR / path


class RenderingSettings(BaseModel):
    """Document rendering (journal templates)."""

    templates_dir: str = "app/formatting/rendering/latex/templates"  # relative → backend/

    @property
    def resolved_templates_dir(self) -> Path:
        path = Path(self.templates_dir)
        return path if path.is_absolute() else BACKEND_DIR / path


class CompilerSettings(BaseModel):
    """LaTeX compilation + DOCX conversion (both run in the same place)."""

    # remote = the latex-compiler Docker service; local = TeX Live/pandoc on this machine
    backend: Literal["local", "remote"] = "remote"
    service_url: str = "http://127.0.0.1:8080"
    # local backend only: TeX engine name (chosen per journal profile) → executable
    engine_paths: dict[str, str] = Field(
        default_factory=lambda: {"lualatex": "lualatex", "pdflatex": "pdflatex", "xelatex": "xelatex"}
    )
    pandoc_path: str = "pandoc"  # local backend only
    timeout_seconds: int = 60
    passes: int = 2


class ValidationSettings(BaseModel):
    """Formatting validation thresholds and policy."""

    min_content_coverage: float = 0.97  # share of manuscript words that must appear in the PDF
    max_overfull_boxes: int = 5
    font_size_tolerance_pt: float = 0.6
    paper_size_tolerance_pt: float = 6.0
    two_column_min_narrow_ratio: float = 0.6  # share of text blocks narrower than half a page
    columns_min_blocks: int = 4  # fewer substantial text blocks → too little text to judge columns
    disabled_checks: list[str] = Field(default_factory=list)  # check ids to skip
    severity_overrides: dict[str, Literal["error", "warning"]] = Field(default_factory=dict)


class AgentSettings(BaseModel):
    """Formatting Agent (LangGraph) behaviour."""

    max_fix_rounds: int = 2  # question/answer rounds after validation before finishing
    instruction_max_chars: int = 4000
    max_content_edits: int = 8  # content changes (rewrite / add / remove) one message may make
    content_context_chars: int = 30000  # how much of the paper new text is written from (read-only context)
    # where paused runs (waiting for answers) are kept; postgres survives restarts
    checkpointer: Literal["memory", "postgres"] = "postgres"


class WorkflowSettings(BaseModel):
    """The full Sankalan workflow (intake → … → final approval)."""

    max_revision_rounds: int = 2  # final validation → revision loops before escalating to the user
    autopilot_default: bool = False  # auto-accept recommended plan/edit decisions (never conflicts or approval)


class RequirementsSettings(BaseModel):
    """Journal guidelines (text / web page / PDF) and the Requirements stage."""

    guideline_max_chars: int = 200_000  # longer guideline documents are refused
    parse_chunk_chars: int = 12_000  # guidelines are read by the LLM in pieces of about this size
    parse_max_chunks: int = 8  # ... and at most this many pieces (the rest is not read)
    fetch_timeout_s: float = 20.0
    fetch_max_bytes: int = 10_000_000


class ModelRef(BaseModel):
    provider: LLMProviderName
    model: str


MUSE_EMBER = ModelRef(provider="openrouter", model="meta/muse-ember-1.1:free")


class ReviewerModel(ModelRef):
    # shorter paper text for this reviewer (e.g. Groq's free tier allows 8,000 tokens per minute)
    max_paper_chars: Optional[int] = None
    # tried right after this reviewer's own model, before the general backups (settings.llm.fallbacks)
    backups: list[ModelRef] = Field(default_factory=list)


class ReviewSettings(BaseModel):
    """The LLM Council: reviews the paper at the baseline and the final candidate.

    Reviewers whose provider has no API key are left out (logged). Override the list
    with REVIEW__REVIEWERS='[{"provider": "openai", "model": "gpt-4o-mini"}, ...]'.
    """

    enabled: bool = True
    reviewers: list[ReviewerModel] = Field(default_factory=lambda: [
        ReviewerModel(provider="openrouter", model="nvidia/nemotron-3.5-super-vl:free"),
        # Meta's Muse Ember (a vendor no other reviewer uses) stands in when Gemini's or Groq's free
        # quota runs out, so the council still reaches two reviewers; it cannot answer without thinking,
        # so it backs up reasoning jobs only, never quick edits
        ReviewerModel(provider="gemini", model="gemini-3.5-flash", backups=[MUSE_EMBER]),
        ReviewerModel(provider="groq", model="openai/gpt-oss-120b", max_paper_chars=12_000, backups=[MUSE_EMBER]),
        # (qwen/qwen3.8-27b on Groq's free tier allows only 1,000 output tokens a minute — too few for a review)
    ])
    # merges the reviews into one report (None: the first reviewer that has a key)
    synthesizer: Optional[ReviewerModel] = Field(
        default_factory=lambda: ReviewerModel(provider="openrouter", model="nvidia/nemotron-3.5-super-vl:free"))
    min_reviewers: int = 2  # fewer answers → the review is recorded as not run
    cross_review: bool = True
    pass_score: float = 3.0  # a criterion passes at this mean score (1-5) or above
    disagreement_spread: int = 2  # reviewers' scores this far apart = a disagreement
    max_paper_chars: int = 60_000  # longer papers are shortened (per section) for the reviewers
    token_budget: int = 400_000  # per council run; cross-review / synthesis are skipped once spent
    temperature: float = 0.2
    max_tokens: int = 8192
    timeout_seconds: int = 240
    max_retries: int = 3  # rate limits (429) are retried after the provider's wait


class RevisionSettings(BaseModel):
    """[5] Revision Agent: targeted edits for the council's issues and the plagiarism decisions."""

    enabled: bool = True
    # the model that plans and drafts the edits (several long calls: Groq's free tier allows too few tokens a minute)
    model: ReviewerModel = ReviewerModel(provider="openrouter", model="nvidia/nemotron-3.5-super-vl:free")
    max_edits: int = 6  # edits proposed per revision round (most important issues first)
    max_paper_chars: int = 40_000  # paper text the planner reads (longer papers: each paragraph shortened)
    context_chars: int = 30_000  # paper text new paragraphs / sections are written from
    temperature: float = 0.2
    max_tokens: int = 8192
    timeout_seconds: int = 180
    max_retries: int = 3
    # "cite" decisions: the source's bibliography entry from Semantic Scholar (by title)
    citation_lookup: bool = True
    semantic_scholar_url: str = "https://api.semanticscholar.org/graph/v1"
    # final validation offers to undo the revision when the council scores the revised paper this much lower
    revert_drop: float = 0.25


class EmbeddingModel(BaseModel):
    provider: Literal["gemini", "openai"]
    model: str


class HumanisationSettings(BaseModel):
    """The opt-in readability pass (Phase 6). Runs only when a workflow is started with
    humanisation on; every rewrite is checked (locked tokens, numbers, length, meaning)."""

    enabled: bool = True
    model: Optional[ReviewerModel] = None  # None: the fast model (llm.fast) — style rewrites are small edits
    # meaning similarity of original vs rewrite; None = not measured (the other checks still apply)
    embedding: Optional[EmbeddingModel] = EmbeddingModel(provider="gemini", model="models/gemini-embedding-001")
    min_similarity: float = 0.88
    min_words: int = 25  # shorter paragraphs are left alone
    max_paragraphs: int = 40  # per run (cost bound)
    max_attempts: int = 2  # per paragraph, then the original is kept
    length_low: float = 0.6  # rewrite length / original length
    length_high: float = 1.3
    min_change: float = 0.05  # rewrites changing fewer words are not offered
    ease_tolerance: float = 2.0  # max drop in reading ease (Flesch) a rewrite may cause
    temperature: float = 0.4
    max_tokens: int = 8192
    timeout_seconds: int = 180
    max_retries: int = 3


class SimilaritySettings(BaseModel):
    """Plagiarism / novelty engine used by the workflow's baseline and final checks."""

    # none: checks are recorded as skipped. checker: the plagiarism checker in plagiarism/
    # (needs PLAGIARISM__SEMANTIC_SCHOLAR_API_KEY, ideally PLAGIARISM__TAVILY_API_KEY, and a
    # logged-in Claude Code CLI — see plagiarism/UPSTREAM_README.md)
    backend: Literal["none", "checker"] = "none"
    timeout_seconds: float = 1200  # a full check took ~9 min on a laptop CPU (SPECTER2 encoding is most of it)


class WorkspaceSettings(BaseModel):
    """Sessions shown in the workspace."""

    default_session_title: str = "Untitled paper"
    max_sessions_listed: int = 100


class JournalSettings(BaseModel):
    """Layered journal requirement profiles (see app/journals/profiles/)."""

    profiles_dir: str = "app/journals/profiles"  # relative paths resolve against backend/
    default_profile: str = "generic"
    validate_on_startup: bool = True  # resolve every profile at boot; fail fast on bad data

    @property
    def resolved_profiles_dir(self) -> Path:
        path = Path(self.profiles_dir)
        return path if path.is_absolute() else BACKEND_DIR / path


class DocumentSettings(BaseModel):
    """Manuscript upload, extraction and structuring."""

    max_upload_mb: int = 20
    allowed_extensions: list[str] = Field(
        default_factory=lambda: [".pdf", ".docx", ".tex", ".md", ".txt"]
    )
    # auto = rule-based first, LLM only when too few sections are found
    section_detection: Literal["auto", "heuristic", "llm"] = "auto"
    min_detected_sections: int = 2
    llm_max_input_chars: int = 60_000


# ════════════════════════════════════════════════════════════
# Root settings object
# ════════════════════════════════════════════════════════════


class Settings(BaseSettings):
    """
    Root settings. Secrets are top-level fields (read from .env by their
    plain names, e.g. GROQ_API_KEY). Application configuration is grouped
    into nested sections overridable with GROUP__FIELD.
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )

    # ── Secrets (.env only — never give these real defaults) ──
    groq_api_key: Optional[SecretStr] = None
    openai_api_key: Optional[SecretStr] = None
    anthropic_api_key: Optional[SecretStr] = None
    gemini_api_key: Optional[SecretStr] = None
    openrouter_api_key: Optional[SecretStr] = None
    # reference lookups for "cite" decisions; the plagiarism checker's key is used when this one isn't set
    semantic_scholar_api_key: Optional[SecretStr] = Field(default=None, validation_alias=AliasChoices(
        "SEMANTIC_SCHOLAR_API_KEY", "PLAGIARISM__SEMANTIC_SCHOLAR_API_KEY"))
    database_url: Optional[SecretStr] = None
    minio_access_key: Optional[SecretStr] = None
    minio_secret_key: Optional[SecretStr] = None

    # ── Application configuration ─────────────────────────────
    app: AppSettings = Field(default_factory=AppSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    rendering: RenderingSettings = Field(default_factory=RenderingSettings)
    compiler: CompilerSettings = Field(default_factory=CompilerSettings)
    journals: JournalSettings = Field(default_factory=JournalSettings)
    documents: DocumentSettings = Field(default_factory=DocumentSettings)
    validation: ValidationSettings = Field(default_factory=ValidationSettings)
    agent: AgentSettings = Field(default_factory=AgentSettings)
    workspace: WorkspaceSettings = Field(default_factory=WorkspaceSettings)
    workflow: WorkflowSettings = Field(default_factory=WorkflowSettings)
    similarity: SimilaritySettings = Field(default_factory=SimilaritySettings)
    requirements: RequirementsSettings = Field(default_factory=RequirementsSettings)
    review: ReviewSettings = Field(default_factory=ReviewSettings)
    revision: RevisionSettings = Field(default_factory=RevisionSettings)
    humanisation: HumanisationSettings = Field(default_factory=HumanisationSettings)

    # ── Convenience accessors ─────────────────────────────────

    def llm_api_key(self, provider: Optional[LLMProviderName] = None) -> Optional[str]:
        """Plain-text API key for the given (or active) provider, if set."""
        provider = provider or self.llm.provider
        if provider == "claude_code":  # no key: the CLI uses its own login; "available" = turned on
            return self.llm.claude_code.command if self.llm.claude_code.enabled else None
        secret: Optional[SecretStr] = getattr(self, f"{provider}_api_key")
        return secret.get_secret_value() if secret else None

    def llm_model(self, provider: Optional[LLMProviderName] = None) -> str:
        """Configured model identifier for the given (or active) provider."""
        provider = provider or self.llm.provider
        return getattr(self.llm.models, provider)


@lru_cache
def get_settings() -> Settings:
    """Cached settings instance. Call ``get_settings.cache_clear()`` in tests."""
    return Settings()
