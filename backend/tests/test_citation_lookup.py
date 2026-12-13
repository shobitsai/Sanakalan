"""Finding the bibliography entry for a "cite" decision on Semantic Scholar (HTTP faked)."""

import httpx
import pytest

from app.revision import citations
from app.revision.citations import SemanticScholarLookup, title_candidates

RESNET = {"title": "Deep Residual Learning for Image Recognition", "year": 2016, "venue": "CVPR",
          "authors": [{"name": "Kaiming He"}], "externalIds": {"DOI": "10.1109/CVPR.2016.90"}, "url": "https://s2/x"}


def test_the_paper_title_inside_a_web_page_title_is_tried_too():
    assert title_candidates("【DAILY READING】Deep Residual Learning for Image Recognition | washing")[-1] == \
        "Deep Residual Learning for Image Recognition"
    assert title_candidates("[PDF] Attention Is All You Need - arXiv")[-1] == "Attention Is All You Need"
    assert title_candidates("Long short-term memory") == ["Long short-term memory"]


@pytest.fixture
def s2(monkeypatch):
    """Answers /paper/search/match with RESNET for the exact paper title only; records the requests."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.params["query"] == RESNET["title"]:
            return httpx.Response(200, json={"data": [RESNET]})
        return httpx.Response(404, json={"error": "Title match not found"})

    real = httpx.AsyncClient
    monkeypatch.setattr(citations.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handle), **kw))

    async def no_wait(_seconds):
        return None
    monkeypatch.setattr(citations.asyncio, "sleep", no_wait)
    return seen


async def test_a_web_copy_is_cited_as_the_original_paper_using_the_key(s2):
    found = await SemanticScholarLookup("https://s2", api_key="secret").find(
        "【DAILY READING】Deep Residual Learning for Image Recognition | washing", "https://washing.space/resnet")
    assert found.title == RESNET["title"] and "DOI: 10.1109/CVPR.2016.90" in found.details
    assert [r.headers.get("x-api-key") for r in s2] == ["secret"] * len(s2)


async def test_no_match_means_no_reference(s2):
    assert await SemanticScholarLookup("https://s2").find("A Page About Something Else - Blog") is None
    assert "x-api-key" not in s2[0].headers  # no key configured: the shared pool


def test_the_plagiarism_checkers_key_is_used_when_no_other_is_set(make_settings):
    settings = make_settings(PLAGIARISM__SEMANTIC_SCHOLAR_API_KEY="from-the-checker")
    assert settings.semantic_scholar_api_key.get_secret_value() == "from-the-checker"
