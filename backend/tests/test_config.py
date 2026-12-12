"""Module 1 — configuration foundation."""

from pathlib import Path

import pytest

from app.config import BACKEND_DIR, Settings


def test_defaults_without_env(make_settings):
    s = make_settings()
    assert s.llm.provider == "openrouter"
    assert s.llm.fallbacks == ["gemini", "groq"]
    assert s.app.api_prefix == "/api"
    assert s.app.ws_prefix == "/ws"
    assert s.database.backend == "memory"
    assert s.storage.backend == "local"
    assert s.compiler.backend == "remote"
    assert s.storage.buckets.outputs == "outputs"
    # secrets have no defaults
    assert s.groq_api_key is None
    assert s.database_url is None


def test_nested_overrides_from_env(make_settings):
    s = make_settings(
        LLM__PROVIDER="openai",
        LLM__MODELS__OPENAI="gpt-4.1",
        COMPILER__BACKEND="local",
        COMPILER__TIMEOUT_SECONDS="90",
        STORAGE__BUCKETS__OUTPUTS="out-test",
        APP__CORS_ORIGINS='["https://example.org"]',
    )
    assert s.llm.provider == "openai"
    assert s.llm_model() == "gpt-4.1"
    assert s.compiler.backend == "local"
    assert s.compiler.timeout_seconds == 90
    assert s.storage.buckets.outputs == "out-test"
    assert s.app.cors_origins == ["https://example.org"]


def test_invalid_override_rejected(make_settings):
    with pytest.raises(Exception):
        make_settings(LLM__PROVIDER="not-a-provider")


def test_secrets_read_from_env_file_and_masked(clean_env, tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text("GROQ_API_KEY=gsk-test-123\nDATABASE_URL=postgresql://u:p@h/db\n")
    s = Settings(_env_file=env_file)
    assert s.llm_api_key("groq") == "gsk-test-123"
    assert s.database_url.get_secret_value() == "postgresql://u:p@h/db"
    # SecretStr never prints the raw value
    assert "gsk-test-123" not in repr(s)
    assert "gsk-test-123" not in str(s.model_dump())


def test_llm_helpers_follow_active_provider(make_settings):
    s = make_settings(LLM__PROVIDER="anthropic", ANTHROPIC_API_KEY="sk-ant-x")
    assert s.llm_api_key() == "sk-ant-x"
    assert s.llm_model() == s.llm.models.anthropic
    assert s.llm_api_key("groq") is None


def test_relative_local_storage_path_resolves_against_backend_dir(make_settings):
    s = make_settings(STORAGE__LOCAL_PATH="my-storage")
    assert s.storage.resolved_local_path == BACKEND_DIR / "my-storage"
