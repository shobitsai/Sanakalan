"""The shared rule allow-list, guideline grounding and guideline sources — pure logic, no LLM or network."""

import json
import typing

import fitz
import pytest

from app.requirements.models import ExtractedRule, ExtractedRules
from app.requirements.parser import GuidelineReadError, LLMGuidelineParser, chunks, ground, quoted_in
from app.requirements.settings import SETTINGS, SettingName
from app.requirements.sources import GuidelineSourceError, _check_url, _page_text, html_text, pdf_text


# ── settings ──────────────────────────────────────────────────

def test_the_llm_schema_lists_every_setting():
    assert set(typing.get_args(SettingName)) == set(SETTINGS)


@pytest.mark.parametrize("name, raw, expected", [
    ("max_pages", "10", 10), ("max_pages", "10 pages", 10), ("max_pages", "No limit", None),
    ("abstract_max_words", "250 words", 250), ("line_spacing", "1.5", 1.5),
    ("keywords_required", "required", True), ("citation_style", "Author-Year", "author-year"),
    ("citation_style", "numbered", "numeric"), ("citation_style", "Harvard", "author-year"),
])
def test_values_are_read_from_words(name, raw, expected):
    assert SETTINGS[name].parse(raw) == expected


@pytest.mark.parametrize("name, raw", [
    ("max_pages", "ten"), ("max_pages", "0"), ("max_pages", "2.5"), ("font_size_pt", "none"), ("columns", "3"),
])
def test_invalid_values_are_refused(name, raw):
    with pytest.raises(ValueError):
        SETTINGS[name].parse(raw)


def test_settings_read_and_override_nested_rules(catalog):
    req = catalog.resolve("generic")
    setting = SETTINGS["abstract_max_words"]
    assert setting.current(req) is None
    overlay = setting.override(150)
    assert overlay == {"front_matter": {"abstract": {"max_words": 150}}}
    assert setting.current(catalog.resolve("generic", overrides=overlay)) == 150
    assert (setting.describe(150), setting.describe(None)) == ("150 words", "no limit")
    assert SETTINGS["double_blind"].describe(True) == "yes"


# ── grounding: every rule needs its sentence ──────────────────

TEXT = """Author guidelines

The abstract should not exceed 150 words.
Papers are limited to   10 pages, including references.
"""


def test_only_rules_quoted_from_the_text_are_kept():
    rules, notes = ground([
        ExtractedRule(setting="abstract_max_words", value="150", quote="The abstract should not exceed 150 words."),
        ExtractedRule(setting="max_pages", value="10", quote="papers are limited to 10 pages"),  # case/spacing differ
        ExtractedRule(setting="max_words", value="8000", quote="Papers must be under 8000 words."),  # invented
        ExtractedRule(setting="columns", value="3", quote="The abstract should not exceed 150 words."),  # invalid
        ExtractedRule(setting="max_pages", value="10 pages", quote="Papers are limited to 10 pages"),  # duplicate
    ], TEXT, "guideline", "guide.pdf", "g1")
    assert [(r.setting, r.value) for r in rules] == [("abstract_max_words", 150), ("max_pages", 10)]
    assert all((r.origin, r.source, r.source_id) == ("guideline", "guide.pdf", "g1") for r in rules)
    assert len(notes) == 2 and "could not be found" in notes[0] and "number of columns" in notes[1]


def test_quotes_must_identify_a_sentence():
    assert quoted_in("“The abstract should not exceed 150 words”", TEXT)
    assert quoted_in("not exceed 150 words", TEXT)
    assert not quoted_in("150 words", TEXT)  # too short to tell where it came from


def test_long_guidelines_are_read_in_pieces():
    text = "\n\n".join(f"Paragraph {i} " + "x" * 40 for i in range(10))
    pieces = chunks(text, 120, 3)
    assert len(pieces) == 3 and all(len(p) <= 120 for p in pieces)
    assert chunks("a" * 250, 100, 10) == ["a" * 100, "a" * 100, "a" * 50]


# ── sources ───────────────────────────────────────────────────

def test_html_pages_are_reduced_to_their_text():
    title, text = html_text("<html><head><title>Guide for Authors</title><style>p{}</style></head><body>"
                            "<nav>Home | Journals</nav><h1>Formatting</h1><p>Use at most&nbsp;10 pages.</p>"
                            "<script>track()</script><ul><li>Abstract: 150 words</li></ul></body></html>")
    assert title == "Guide for Authors"
    assert text == "Formatting\n\nUse at most 10 pages.\n\nAbstract: 150 words"


def _pdf(text: str) -> bytes:
    document = fitz.open()
    document.new_page().insert_text((72, 72), text)
    return document.tobytes()


def test_pdf_guidelines_are_read():
    assert "at most 10 pages" in pdf_text(_pdf("Papers have at most 10 pages."))
    assert "at most 10 pages" in _page_text("https://x.org/guide.pdf", _pdf("Papers have at most 10 pages."),
                                            "application/octet-stream", None)[1]
    with pytest.raises(GuidelineSourceError):
        pdf_text(b"not a pdf")


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://example.org/x", "http://localhost:8765/api",
                                 "http://127.0.0.1/", "http://10.0.0.5/guide", "guide.html"])
async def test_only_public_web_pages_are_fetched(url):
    with pytest.raises(GuidelineSourceError):
        await _check_url(url)


# ── the LLM parser survives malformed structured answers ──────

class _GroqError(Exception):
    """Shaped like groq.BadRequestError: the rejected generation is in `body`."""

    def __init__(self, code: str, generation: str) -> None:
        super().__init__(f"Error code: 400 - {code}")
        self.body = {"error": {"code": code, "failed_generation": generation}}


class _Answers:
    """A chat model that gives these answers in turn (exceptions are raised)."""

    def __init__(self, *answers) -> None:
        self.answers, self.calls = list(answers), 0

    def get_chat_model(self):
        return self

    def with_structured_output(self, _schema, **_kwargs):
        return self

    async def ainvoke(self, _messages):
        self.calls += 1
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


RULE = {"setting": "line_numbers", "value": "yes", "quote": "Line numbers are required in all manuscripts."}


@pytest.mark.parametrize("error", [
    _GroqError("tool_use_failed", json.dumps({"name": "extracted_rules", "arguments": {"rules": [RULE]}})),
    _GroqError("tool_use_failed", json.dumps([RULE])),  # no tool call, just the list
])
async def test_rules_are_recovered_from_a_rejected_tool_call(error):
    model = _Answers(error)
    rules = await LLMGuidelineParser(model, 1000, 4).extract("Line numbers are required in all manuscripts.")
    assert [(r.setting, r.value) for r in rules] == [("line_numbers", "yes")] and model.calls == 1


async def test_an_unreadable_answer_is_retried_once():
    prose = _GroqError("output_parse_failed", "We need to output a list of rules...")
    model = _Answers(prose, ExtractedRules(rules=[ExtractedRule(**RULE)]))
    assert len(await LLMGuidelineParser(model, 1000, 4).extract("Line numbers are required.")) == 1

    with pytest.raises(GuidelineReadError):  # nothing could be read at all
        await LLMGuidelineParser(_Answers(prose, prose), 1000, 4).extract("Line numbers are required.")
    with pytest.raises(RuntimeError):  # other errors (network, quota) are not hidden
        await LLMGuidelineParser(_Answers(RuntimeError("quota")), 1000, 4).extract("Line numbers are required.")


async def test_xml_style_tool_calls_are_recovered():
    generation = ('<tool_call>\n<function=extracted_rules>\n<parameter=rules>\n'
                  f'{json.dumps([RULE])}\n</parameter>\n</function>\n</tool_call>')
    rules = await LLMGuidelineParser(_Answers(_GroqError("tool_use_failed", generation)), 1000, 4).extract("x")
    assert [(r.setting, r.value) for r in rules] == [("line_numbers", "yes")]
