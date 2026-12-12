"""Humanisation (Phase 6): locked tokens, deterministic checks, bounded retries, and the stage in the workflow."""

import random

import pytest

from app.db.models import VersionKind
from app.documents.models import Manuscript, Section
from app.humanisation import (
    HumanisationApplyError, NoMeaningCheck, StyleHumaniser, StyleRewriter, StyleRules, TokenError, apply_style,
    protect, restore,
)
from app.humanisation.checks import length_problem, numbers_changed, reading_ease, skip_reason
from app.humanisation.meaning import MeaningCheck, cosine
from app.llm.structured import Usage
from app.llm.text import plain_typography
from tests.samples import PAPER

# ── de-tex / re-tex ───────────────────────────────────────────

LOCKED = [r"\cite{ke2017}", r"\cite[p.~3]{hong2016,breiman2001}", r"\eqref{eq:mape}", r"\ref{tab:1}", "$x_t^2$",
          r"\(\hat{y}_{t+24}\)", r"\emph{very {nested} text}", r"\%", "[3]", "[2, 5]", "[4–6]",
          "[TODO: repository link]", "https://example.org/data?x=1", r"\begin{equation}a=b\end{equation}"]
PROSE = ["the", "campus", "load", "forecast", "was", "compared", "with", "models", "and", "results", "show",
         "clearly", "that", "we", "use", "hourly", "data", "from", "buildings", "42", "4.1%", "in", "2023,"]


def _paragraph(rng: random.Random) -> str:
    return " ".join(rng.choice(LOCKED) if rng.random() < 0.25 else rng.choice(PROSE)
                    for _ in range(rng.randint(5, 40)))


def test_locking_and_restoring_round_trips_for_any_paragraph():
    rng = random.Random(6)
    for _ in range(500):
        paragraph = _paragraph(rng)
        locked = protect(paragraph)
        assert "\\" not in locked.text and "$" not in locked.text  # no LaTeX left for the model to touch
        assert restore(locked.text, locked) == paragraph
        # tokens may move with their words: a reordered rewrite restores every span exactly once
        words = locked.text.split(" ")
        rng.shuffle(words)
        restored = restore(" ".join(words), locked)
        assert sorted(restored.split(" ")) == sorted(paragraph.split(" "))


def test_a_lost_repeated_or_invented_token_fails_the_paragraph():
    locked = protect(r"As \cite{ke2017} shows, error falls by 18% [3].")
    assert locked.text == "As [[T1]] shows, error falls by 18% [[T2]]."
    for broken, problem in [("As shown, error falls by 18% [[T2]].", r"lost \cite{ke2017}"),
                            ("[[T1]] [[T1]] error falls by 18% [[T2]].", r"repeated \cite{ke2017}"),
                            ("[[T1]] error falls [[T3]] by 18% [[T2]].", "invented [[T3]]"),
                            ("[[T1]] error falls by 18% [[T2]] ]].", "broken token marks")]:
        with pytest.raises(TokenError, match=problem.replace("\\", "\\\\").replace("[", r"\[")):
            restore(broken, locked)
    with pytest.raises(TokenError):
        protect("A paragraph that already contains [[ brackets ]].")


def test_model_typography_is_made_plain_unless_the_author_used_it():
    assert plain_typography("day\u2011ahead\u00a0load\u200b") == "day-ahead load"
    assert plain_typography("10\u202fkW and day\u2011ahead", original="10\u202fkW") == "10\u202fkW and day-ahead"


# ── deterministic checks ──────────────────────────────────────

def test_numbers_must_stay_exactly_as_written():
    before = "LightGBM reached 4.1% MAPE on 8,760 hours of 2023 using 42 buildings."
    assert numbers_changed(before, "On 8760 hours of 2023, LightGBM reached 4.1% MAPE using 42 buildings.") is None
    assert numbers_changed(before, "LightGBM reached about 4% MAPE on 8,760 hours of 2023 with forty-two buildings.") \
        == "numbers changed: lost 4.1, 42; added 4"


def test_length_readability_and_what_is_left_alone():
    assert length_problem("one two three four five six seven eight nine ten", "one two three", 0.6, 1.3) \
        .startswith("too short")
    assert length_problem("a b c d", "a b c d e", 0.6, 1.3) is None
    hard = ("The utilisation of computationally intensive methodologies necessitates considerable organisational "
            "investment, particularly regarding the institutionalisation of specialised infrastructural capabilities "
            "and the consolidation of interdisciplinary methodological expertise.")
    easy = ("Heavy methods need a lot of money. Groups must build their own tools and teams. That takes time and "
            "people, and it is hard for small labs to do.")
    assert reading_ease(easy) > reading_ease(hard)
    assert skip_reason("Table 1. Errors by model.", "Table 1. Errors by model.", 25) == "a table or caption"
    assert skip_reason("Short one.", "Short one.", 25) == "too short to gain from a rewrite"
    assert cosine([1.0, 0.0], [1.0, 0.0]) == 1.0


# ── the humaniser ─────────────────────────────────────────────

LONG = ("In order to make it possible for the energy managers of the university to make use of the forecasts, "
        "it is worth noting that the model was trained on data from 42 buildings as described in [1], and this "
        "was done in a way that is considered to be efficient.")
M = Manuscript(
    content_format="plain", title="T", abstract=LONG, keywords=["k"],
    sections=[Section(heading="Introduction", source_heading="1 Introduction", content=f"Short intro [1].\n\n{LONG}\n\n{LONG.replace('42', '7')}"),
              Section(heading="Results", source_heading="2 Results", content="Table 1. Errors.\nA | 1 | 2\nB | 3 | 4")],
    references=["A. Author, Energy, 2020."],
)


class ScriptedRewriter(StyleRewriter):
    """Answers each call with `script(call_number, paragraphs, feedback)`; records the calls."""

    def __init__(self, script) -> None:
        self.script, self.calls = script, []

    async def rewrite(self, label, paragraphs, feedback, content_format):
        self.calls.append((label, dict(paragraphs), dict(feedback)))
        answer = self.script(len(self.calls), paragraphs, feedback)
        if isinstance(answer, Exception):
            raise answer
        return answer, Usage(input_tokens=100, output_tokens=50)


def _plain(text: str) -> str:
    return (text.replace("In order to make it possible for", "To help").replace("it is worth noting that ", "")
            .replace("and this was done in a way that is considered to be efficient.", "and training was efficient."))


class FixedMeaning(MeaningCheck):
    def __init__(self, value: float) -> None:
        self.value, self.pairs = value, []

    async def similarities(self, pairs):
        self.pairs += pairs
        return [self.value] * len(pairs)


async def test_prose_is_rewritten_with_locked_citations_and_the_rest_is_left_alone():
    rewriter = ScriptedRewriter(lambda _n, paragraphs, _f: {n: _plain(t) for n, t in paragraphs.items()})
    proposal = await StyleHumaniser(rewriter, FixedMeaning(0.95)).propose(M)

    assert [(label, list(p)) for label, p, _ in rewriter.calls] == [("the abstract", [1]), ("the “Introduction” section", [2, 3])]
    assert "[[T1]]" in rewriter.calls[0][1][1] and "[1]" not in rewriter.calls[0][1][1]  # the citation was locked
    abstract, intro, results = proposal.parts
    [p] = abstract.changed()
    assert p.after.startswith("To help the energy managers") and "[1]" in p.after and p.similarity == 0.95
    assert p.ease_after > p.ease_before and p.attempts == 1
    assert [q.number for q in intro.changed()] == [2, 3] and intro.skipped == ["¶1: too short to gain from a rewrite"]
    assert (results.paragraphs, results.skipped) == ([], ["¶1: a table or caption"])
    assert (proposal.input_tokens, proposal.output_tokens) == (200, 100)


async def test_a_failed_check_gets_one_more_attempt_with_the_reason_then_the_original_stays():
    def script(call, paragraphs, feedback):
        if call == 1:  # loses the citation token
            return {1: _plain(paragraphs[1]).replace("[[T1]]", "")}
        if call == 2:  # fixed, using the feedback
            assert "tokens: lost [1]" in feedback[1]
            return {1: _plain(paragraphs[1])}
        return {n: t.replace("42", "forty-two").replace("7", "seven") for n, t in paragraphs.items()}  # numbers
    rewriter = ScriptedRewriter(script)
    proposal = await StyleHumaniser(rewriter, NoMeaningCheck()).propose(M)

    [p] = proposal.parts[0].changed()
    assert (p.attempts, p.similarity) == (2, None)
    intro = proposal.parts[1]
    assert not intro.changed() and len(rewriter.calls) == 4  # 2 attempts for the abstract, 2 for the introduction
    assert all(q.after == q.before and "failed the checks twice (numbers changed: lost" in q.kept for q in intro.paragraphs)


async def test_a_rewrite_that_drifts_in_meaning_is_not_offered():
    rewriter = ScriptedRewriter(lambda _n, paragraphs, _f: {n: _plain(t) for n, t in paragraphs.items()})
    proposal = await StyleHumaniser(rewriter, FixedMeaning(0.7), StyleRules(min_similarity=0.88)).propose(M)
    assert not proposal.changed_parts()
    assert "the meaning drifted (similarity 0.700, at least 0.88 needed)" in proposal.parts[0].paragraphs[0].kept
    assert "meaning drifted" in rewriter.calls[1][2][1]  # the second attempt was told why


async def test_trivial_or_harder_to_read_rewrites_are_not_offered():
    def script(call, paragraphs, _feedback):
        if call == 1:  # the abstract: one word changed — not worth a review
            return {1: paragraphs[1].replace("In order to", "So as to")}
        return {n: t.replace("it is worth noting that the model was trained", "it is noteworthy that the "
                             "computationally sophisticated methodological apparatus was institutionally trained")
                for n, t in paragraphs.items()}  # the introduction: harder to read, twice
    rewriter = ScriptedRewriter(script)
    proposal = await StyleHumaniser(rewriter, NoMeaningCheck(), StyleRules(length_high=2)).propose(M)
    abstract, intro, _ = proposal.parts
    assert abstract.paragraphs[0].after == abstract.paragraphs[0].before and not abstract.paragraphs[0].kept
    assert not proposal.changed_parts()
    assert all("it became harder to read (reading ease" in q.kept for q in intro.paragraphs)
    assert "harder to read" in rewriter.calls[2][2][2]  # the retry was told why


async def test_a_model_that_fails_stops_the_pass_with_a_reason():
    rewriter = ScriptedRewriter(lambda *_: RuntimeError("429 RESOURCE_EXHAUSTED"))
    proposal = await StyleHumaniser(rewriter, NoMeaningCheck()).propose(M)
    assert len(rewriter.calls) == 1 and "quota or rate limit" in proposal.unavailable


async def test_the_run_limit_bounds_how_many_paragraphs_are_rewritten():
    rewriter = ScriptedRewriter(lambda _n, paragraphs, _f: {n: _plain(t) for n, t in paragraphs.items()})
    proposal = await StyleHumaniser(rewriter, NoMeaningCheck(), StyleRules(max_paragraphs=2)).propose(M)
    assert sum(len(p.changed()) for p in proposal.parts) == 2
    assert "¶3: beyond this run's limit of 2 paragraphs" in proposal.parts[1].skipped


async def test_accepted_rewrites_change_only_their_paragraphs():
    rewriter = ScriptedRewriter(lambda _n, paragraphs, _f: {n: _plain(t) for n, t in paragraphs.items()})
    proposal = await StyleHumaniser(rewriter, NoMeaningCheck()).propose(M)
    intro = proposal.parts[1]
    styled = apply_style(M, [intro])
    assert styled.abstract == M.abstract and styled.sections[1] == M.sections[1]
    paragraphs = styled.sections[0].content.split("\n\n")
    assert paragraphs[0] == "Short intro [1]." and paragraphs[1] == _plain(LONG)
    stale = M.model_copy(update={"sections": [M.sections[0].model_copy(update={"content": "Other text."}), M.sections[1]]})
    with pytest.raises(HumanisationApplyError, match="Introduction"):
        apply_style(stale, [intro])


# ── the stage in the workflow ─────────────────────────────────

def _humaniser():
    rewriter = ScriptedRewriter(lambda _n, paragraphs, _f: {
        n: t.replace("We cache video at the network edge.", "We cache video at the edge.")
        for n, t in paragraphs.items()})
    return StyleHumaniser(rewriter, NoMeaningCheck())


async def _run(ws, **options):
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)
    await ws.workflow.start(session.id, autopilot=True, **options)
    await ws.workflow.wait(session.id)
    return session, original


async def _answer(ws, session_id, by):
    pending = await ws.workflow.decisions(session_id, pending_only=True)
    await ws.workflow.decide(session_id, {d.id: by(d) for d in pending})
    await ws.workflow.wait(session_id)


async def test_each_section_is_reviewed_and_accepting_makes_a_humanised_version(make_workspace):
    ws = make_workspace(humaniser=_humaniser())
    session, original = await _run(ws, humanisation=True)

    [ask] = await ws.workflow.decisions(session.id, pending_only=True)  # autopilot never accepts a rewrite
    assert (ask.key, ask.kind, ask.autopilot, ask.prompt) == (
        "style:abstract", "review_diff", False, "Clearer wording for the abstract")
    assert ask.context["after"].startswith("We cache video at the edge. We cache video at the edge.")
    assert "Meaning similarity was not measured" in ask.reason and "checked to be unchanged" in ask.reason

    await _answer(ws, session.id, lambda d: "accept")
    run = await ws.workflow.latest(session.id)
    styled = await ws.versions.get(session.id, run.stage("humanisation").version_id)
    assert (styled.kind, styled.created_by_stage, styled.changed_sections) == (
        VersionKind.HUMANISED, "humanisation", ["abstract"])
    assert "disclose AI-assisted" in styled.summary
    before = await ws.versions.manuscript(session.id, original.id)
    after = await ws.versions.manuscript(session.id, styled.id)
    assert after.abstract.startswith("We cache video at the edge.") and after.sections == before.sections
    assert [d.key for d in await ws.workflow.decisions(session.id, pending_only=True)] == ["approval.final"]


async def test_keeping_the_wording_changes_nothing_and_off_means_skipped(make_workspace):
    ws = make_workspace(humaniser=_humaniser())
    session, _ = await _run(ws, humanisation=True)
    await _answer(ws, session.id, lambda d: "reject")
    run = await ws.workflow.latest(session.id)
    assert run.stage("humanisation").summary == "You kept your wording — nothing changed."
    assert not [v for v in await ws.versions.list(session.id) if v.kind == VersionKind.HUMANISED]

    session, _ = await _run(ws)
    run = await ws.workflow.latest(session.id)
    assert run.stage("humanisation").summary == "Off for this run."
