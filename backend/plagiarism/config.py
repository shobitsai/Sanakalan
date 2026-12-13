"""
config.py — every setting, key and limit of the checker, overridable from backend/.env.

Values are read from the environment first, then backend/.env (by absolute path, so the
working directory doesn't matter). See .env.example for the documented list.
"""

import os
from functools import lru_cache
from pathlib import Path

# The models run on PyTorch. If TensorFlow is also installed, stop `transformers` from importing
# it (a Keras 3 install makes that import crash). Set before any module imports transformers.
os.environ.setdefault("USE_TF", "0")
os.environ.setdefault("TRANSFORMERS_NO_TF", "1")

from pydantic_settings import BaseSettings

_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"   # backend/.env


class Settings(BaseSettings):
    # ── Redis / Celery ──────────────────────────────────────────────────
    REDIS_URL: str = "redis://localhost:6379/0"
    CELERY_BROKER_URL: str = "redis://localhost:6379/1"
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"
    REDIS_TTL_SECONDS: int = 900          # uploaded PDFs and results expire after this
    FRONTEND_ORIGIN: str = "http://localhost:3000"

    # ── LLM: Claude Code (`claude -p`) ──────────────────────────────────
    # Uses the account linked via Connect Claude, the machine's Claude login, or
    # ANTHROPIC_API_KEY (hosted deployments).
    CLAUDE_BIN: str = "claude"
    CLAUDE_CONFIG_DIR: str = "data/claude-config"   # relative to backend/
    CLAUDE_MODEL: str = "claude-sonnet-5-5"
    CLAUDE_TIMEOUT_SECONDS: int = 300
    CLAUDE_RETRIES: int = 1
    EXTRACT_MODE: str = "text"            # text: send our extracted text · pdf: Claude reads the PDF file

    # ── Search lanes ────────────────────────────────────────────────────
    SEARCH_LANES: str = "semantic_scholar,web"   # comma list; "web" also enables the web agent

    # ── Semantic Scholar (lane A) ───────────────────────────────────────
    SEMANTIC_SCHOLAR_API_KEY: str = ""
    S2_RATE_LIMIT_RPS: float = 1.0        # the key allows 1 request/second on every endpoint
    S2_MAX_RETRIES: int = 3               # retries on HTTP 429 (waits 1, 2, 4 s), then one anonymous try
    S2_MAX_QUERIES: int = 4               # keyword queries sent to /paper/search per check
    S2_MAX_SNIPPET_QUERIES: int = 5       # claims/sentences sent to /snippet/search per check
    S2_SEARCH_LIMIT: int = 20             # results per /paper/search query (max 100)
    S2_SNIPPET_LIMIT: int = 10            # full-text passages per /snippet/search query

    # ── Tavily web search (lane B + agent) ──────────────────────────────
    TAVILY_API_KEY: str = ""              # without it the web lane and agent are skipped
    TAVILY_SEARCH_DEPTH: str = "basic"    # basic = 1 credit, advanced = 2 credits
    TAVILY_MAX_RESULTS: int = 10
    TAVILY_EXTRACT_DEPTH: str = "basic"   # basic = 1 credit per 5 pages, advanced = 2

    # ── Web agent budget ────────────────────────────────────────────────
    WEB_AGENT_ENABLED: bool = True
    AGENT_MAX_STEPS: int = 6              # Claude turns
    AGENT_MAX_COMPARES: int = 8           # pages opened and aligned
    AGENT_MAX_SEARCHES: int = 10          # Tavily searches

    # ── Pipeline limits ─────────────────────────────────────────────────
    DISCOVERY_WORKERS: int = 8            # parallel search jobs
    MAX_SOURCES_TO_VERIFY: int = 10       # sources whose full text is fetched and aligned
    PRESCREEN_MIN_SCORE: float = 0.5      # candidates below this are never opened
    MAX_UPLOAD_SENTENCES: int = 250       # sentences of the uploaded paper that are compared
    MAX_EVIDENCE_PAIRS: int = 12          # evidence pairs kept per source
    MAX_PAPER_CHARS: int = 150_000        # uploaded paper text sent to Claude
    FETCH_TIMEOUT_SECONDS: int = 25
    FETCH_MAX_MB: int = 20
    MAX_SOURCE_SENTENCES: int = 2000      # sentences of a source that are compared

    # ── Embedding models ────────────────────────────────────────────────
    SPECTER2_BASE_MODEL: str = "allenai/specter2_base"
    SPECTER2_ADAPTER: str = "allenai/specter2"
    SENTENCE_MODEL: str = "sentence-transformers/all-MiniLM-L6-v2"

    # ── Decision thresholds ─────────────────────────────────────────────
    # Calibrated on the 20-paper set (tests/run_synthetic.py): true sources scored >= 0.956 whole-paper
    # and >= 0.889 per paraphrased sentence; originals' closest coincidental pair was 0.853.
    TIER1_THRESHOLD: float = 0.93         # SPECTER2 whole-paper similarity that can support a judgement
    TIER2_THRESHOLD: float = 0.87         # sentence meaning similarity for an evidence pair
    LEXICAL_THRESHOLD: float = 0.50       # share of a sentence's 5-word sequences in the source
    MIN_LEXICAL_PAIRS: int = 2            # copied sentences that flag a source on their own
    MIN_SEMANTIC_PAIRS: int = 2           # paraphrased pairs needed when Claude is unavailable

    def lane(self, name: str) -> bool:
        return name in {x.strip() for x in self.SEARCH_LANES.split(",")}

    # extra="ignore": unknown keys left in .env must not crash startup
    # Sankalan: every setting is PLAGIARISM__<NAME> in backend/.env (e.g. PLAGIARISM__TAVILY_API_KEY),
    # so it can't be confused with the main app's settings in the same file.
    model_config = {"env_file": str(_ENV_FILE), "env_file_encoding": "utf-8", "extra": "ignore",
                    "env_prefix": "PLAGIARISM__"}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
