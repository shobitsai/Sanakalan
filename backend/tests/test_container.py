"""Composition root and app factory — wiring comes from configuration."""

import pytest
from fastapi.testclient import TestClient

from app.container import Container
from app.main import create_app
from app.storage.local_storage import LocalArtifactStorage


@pytest.fixture
def app_settings(make_settings, tmp_path):
    return make_settings(
        GROQ_API_KEY="gsk-test",
        STORAGE__LOCAL_PATH=str(tmp_path),
        APP__NAME="Config Test App",
        APP__CORS_ORIGINS='["http://ui.test"]',
    )


async def test_container_builds_without_fastapi(app_settings):
    container = await Container.build(app_settings)
    try:
        assert isinstance(container.storage, LocalArtifactStorage)
        assert container.llm_provider.describe() == "Groq (openai/gpt-oss-120b)"
        session = await container.workspace.sessions.create(journal_id="ieee")  # usable without HTTP
        assert (await container.workspace.sessions.get(session.id)).journal_id == "ieee"
    finally:
        await container.aclose()


async def test_postgres_backend_without_url_fails_fast(make_settings):
    s = make_settings(GROQ_API_KEY="gsk-test", DATABASE__BACKEND="postgres")
    with pytest.raises(ValueError, match="DATABASE_URL"):
        await Container.build(s)


async def test_minio_backend_without_credentials_fails_fast(make_settings):
    s = make_settings(GROQ_API_KEY="gsk-test", STORAGE__BACKEND="minio")
    with pytest.raises(ValueError, match="MINIO_ACCESS_KEY"):
        await Container.build(s)


def test_app_factory_applies_configuration(app_settings):
    with TestClient(create_app(app_settings)) as client:
        health = client.get("/health").json()
        assert health["service"] == "Config Test App"
        assert health["llm_provider"] == "openrouter"
        assert health["llm_chain"] == "Groq (openai/gpt-oss-120b)"  # only Groq has a key here

        # REST routes mounted under app.api_prefix
        assert client.get("/api/journals").status_code == 200

        # CORS origins come from config
        pre = client.options(
            "/api/journals",
            headers={"Origin": "http://ui.test", "Access-Control-Request-Method": "GET"},
        )
        assert pre.headers.get("access-control-allow-origin") == "http://ui.test"

        # WebSocket route mounted under app.ws_prefix, dependencies resolved via container
        with client.websocket_connect("/ws/agent/unknown-session") as ws:
            assert ws.receive_json() == {"type": "error", "message": "Session not found", "data": {}}
