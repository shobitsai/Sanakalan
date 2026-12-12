"""Workspace API: sessions, upload, runs, answers, versions, downloads, system — real routing, fake agent."""

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import get_compiler, get_workspace
from app.main import create_app
from tests.samples import PAPER
from tests.stubs import FakeCompiler


@pytest.fixture
def client(make_settings, tmp_path, make_workspace):
    app = create_app(make_settings(GROQ_API_KEY="gsk-test", STORAGE__LOCAL_PATH=str(tmp_path)))
    with TestClient(app) as test_client:
        workspace = make_workspace()
        app.dependency_overrides[get_workspace] = lambda: workspace
        app.dependency_overrides[get_compiler] = lambda: FakeCompiler()
        yield test_client


def _new_session(client, **body) -> dict:
    response = client.post("/api/sessions", json=body)
    assert response.status_code == 201
    return response.json()


def _formatted_session(client) -> tuple[str, list[dict]]:
    sid = _new_session(client)["id"]
    client.post(f"/api/sessions/{sid}/document", data={"text": PAPER})
    client.post(f"/api/sessions/{sid}/runs", json={})
    return sid, client.get(f"/api/sessions/{sid}/versions").json()


def test_session_crud(client):
    session = _new_session(client, journal_id="ieee")
    assert (session["journal_id"], session["article_type"], session["status"]) == ("ieee", "journal", "idle")
    assert any(s["id"] == session["id"] for s in client.get("/api/sessions").json())
    patched = client.patch(f"/api/sessions/{session['id']}", json={"title": "My paper", "journal_id": "acm"}).json()
    assert (patched["title"], patched["journal_id"], patched["article_type"]) == ("My paper", "acm", "conference")
    assert client.delete(f"/api/sessions/{session['id']}").status_code == 204
    assert client.get(f"/api/sessions/{session['id']}").status_code == 404


def test_upload_run_answer_flow(client):
    sid = _new_session(client, journal_id="elsevier")["id"]
    uploaded = client.post(f"/api/sessions/{sid}/document", data={"text": PAPER}).json()
    assert uploaded["version"]["number"] == 1 and uploaded["version"]["kind"] == "original"

    events = client.post(f"/api/sessions/{sid}/runs", json={}).json()
    assert events[-1]["type"] == "questions"
    questions = client.get(f"/api/sessions/{sid}/questions").json()
    assert questions and client.get(f"/api/sessions/{sid}").json()["status"] == "awaiting_input"

    events = client.post(f"/api/sessions/{sid}/answers",
                         json={"answers": {q["id"]: "Not applicable." for q in questions}}).json()
    assert [e["type"] for e in events][-2:] == ["version", "done"]
    versions = client.get(f"/api/sessions/{sid}/versions").json()
    assert [(v["number"], v["kind"]) for v in versions] == [(1, "original"), (2, "formatted")]
    roles = [m["role"] for m in client.get(f"/api/sessions/{sid}/messages").json()]
    assert roles == ["event", "user", "assistant", "user", "assistant"]


def test_version_files_and_exports(client):
    sid, versions = _formatted_session(client)
    v2 = versions[-1]["id"]
    inline = client.get(f"/api/sessions/{sid}/versions/{v2}/files/pdf")
    assert inline.headers["content-type"] == "application/pdf" and inline.content.startswith(b"%PDF")
    assert inline.headers["content-disposition"].startswith("inline;")
    download = client.get(f"/api/sessions/{sid}/versions/{v2}/files/tex", params={"download": True})
    assert download.headers["content-disposition"] == "attachment; filename*=UTF-8''edge-caching-for-video-v2.tex"
    docx = client.get(f"/api/sessions/{sid}/versions/{v2}/docx")
    assert docx.status_code == 200 and "edge-caching-for-video-v2.docx" in docx.headers["content-disposition"]
    assert client.get(f"/api/sessions/{sid}/versions/{v2}/report").json()["version_id"] == v2
    assert client.get(f"/api/sessions/{sid}/versions/{v2}/manuscript").json()["title"] == "Edge Caching for Video"
    assert client.get(f"/api/sessions/{sid}/versions/{v2}/files/secrets").status_code == 422  # only known files


def test_recompile_endpoint(client):
    sid, versions = _formatted_session(client)
    tex = client.get(f"/api/sessions/{sid}/versions/{versions[-1]['id']}/files/tex").text
    response = client.post(f"/api/sessions/{sid}/versions", json={"latex_source": tex.replace("It works.", "Works!")})
    assert response.status_code == 201
    body = response.json()
    assert body["compiled"] and body["version"]["kind"] == "edited" and body["version"]["number"] == 3
    assert body["report"]["version_id"] == body["version"]["id"]


def test_websocket_streams_a_run(client):
    sid = _new_session(client)["id"]
    client.post(f"/api/sessions/{sid}/document", data={"text": PAPER})
    with client.websocket_connect(f"/ws/agent/{sid}") as ws:
        ws.send_json({"command": "run"})
        types = []
        while not types or types[-1] not in ("done", "questions", "error"):
            types.append(ws.receive_json()["type"])
        assert types[0] == "status" and types[-2:] == ["version", "done"]
        ws.send_json({"command": "answer", "answers": {}})  # nothing pending → reported, socket stays open
        assert ws.receive_json()["type"] == "error"


def test_system_info_reports_buildable_classes(client):
    info = client.get("/api/system").json()
    assert info["llm"]["provider"] == "groq" and ".pdf" in info["upload_formats"]
    assert info["default_journal"] == {"journal_id": "generic", "article_type": "research"}
    assert info["compiler"]["classes"]["IEEEtran"] is True and info["compiler"]["classes"]["sn-jnl"] is False


def test_errors_have_a_consistent_shape(client):
    sid = _new_session(client)["id"]
    response = client.post(f"/api/sessions/{sid}/runs", json={})
    assert response.status_code == 409 and response.json()["error"] == "no_document"
    assert client.post(f"/api/sessions/{sid}/answers", json={"answers": {}}).json()["error"] == "not_awaiting_input"
    missing = client.get("/api/sessions/missing/versions")
    assert missing.status_code == 404 and missing.json()["error"] == "session_not_found"
    assert client.post("/api/sessions", json={"journal_id": "nope"}).json()["error"] == "journal_not_found"
    assert client.get(f"/api/sessions/{sid}/versions/nope").json()["error"] == "version_not_found"
    assert client.post(f"/api/sessions/{sid}/document", data={}).status_code == 422


def test_guidelines_api(client):
    sid = _new_session(client)["id"]
    added = client.post(f"/api/sessions/{sid}/guidelines", json={"text": "Submit online.", "label": "Guide"})
    assert added.status_code == 201
    body = added.json()
    assert (body["label"], body["kind"], body["chars"], body["rules"]) == ("Guide", "text", 14, [])
    assert "text" not in body  # the full text stays on the server
    assert [g["id"] for g in client.get(f"/api/sessions/{sid}/guidelines").json()] == [body["id"]]

    assert client.post(f"/api/sessions/{sid}/guidelines", json={"text": "a", "url": "https://x.org"}).status_code == 422
    assert client.post(f"/api/sessions/{sid}/guidelines", json={"url": "http://localhost/x"}).status_code == 422
    uploaded = client.post(f"/api/sessions/{sid}/guidelines/file", files={"file": ("g.txt", b"Use 10 pages.", "text/plain")})
    assert uploaded.status_code == 201 and uploaded.json()["kind"] == "text"

    assert client.delete(f"/api/sessions/{sid}/guidelines/{body['id']}").status_code == 204
    assert client.delete(f"/api/sessions/{sid}/guidelines/{body['id']}").status_code == 404
    assert client.get(f"/api/sessions/{sid}/requirements").json() == []
    assert client.get("/api/sessions/nope/guidelines").status_code == 404


def test_reviews_api(make_settings, tmp_path, make_workspace):
    from app.db.memory import InMemoryRepository
    from app.review import ReviewReport

    repository = InMemoryRepository()
    app = create_app(make_settings(GROQ_API_KEY="gsk-test", STORAGE__LOCAL_PATH=str(tmp_path)))
    with TestClient(app) as client:
        workspace = make_workspace(repository=repository)
        app.dependency_overrides[get_workspace] = lambda: workspace
        sid = _new_session(client)["id"]
        assert client.get(f"/api/sessions/{sid}/reviews").json() == []
        report = ReviewReport(session_id=sid, version_id="v1", rubric_version="r", content_hash="h", available=False,
                              pass_score=3.0, limitations=["No reviewer model has an API key configured."])
        client.portal.call(repository.add_review, report)

        [summary] = client.get(f"/api/sessions/{sid}/reviews").json()
        assert (summary["id"], summary["available"], summary["reviewers"]) == (report.id, False, 0)
        assert summary["headline"] == "Not reviewed — No reviewer model has an API key configured."
        assert client.get(f"/api/sessions/{sid}/reviews/{report.id}").json()["limitations"] == report.limitations
        assert client.get(f"/api/sessions/{sid}/reviews/nope").status_code == 404
        assert client.get("/api/sessions/nope/reviews").status_code == 404
