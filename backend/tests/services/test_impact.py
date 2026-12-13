"""Phase 7 — impact analysis at final validation: re-check only what a change can affect, and never
carry a pass over an edit (the plan's exit test)."""

from app.documents.models import Manuscript, Section
from app.humanisation import NoMeaningCheck, StyleHumaniser, StyleRules
from app.humanisation.rewriter import StyleRewriter
from app.llm.structured import Usage
from app.review import CouncilSettings, LLMReviewCouncil, content_hash
from app.similarity.models import SimilarityFinding, SimilarityReport
from app.similarity.ports import SimilarityEngine
from app.validation import CheckFamily, LedgerStatus
from app.workflow.impact import impact
from tests.samples import PAPER
from tests.stubs import FakeReviewerModel, council_cross, council_review


class RecordingEngine(SimilarityEngine):
    """Flags nothing; records which parts each check was asked about (None = the whole paper)."""

    name = "fake"

    def __init__(self) -> None:
        self.calls: list = []

    async def check(self, manuscript, version_id, only_parts=None):
        self.calls.append(only_parts)
        return SimilarityReport(engine=self.name, available=True, similarity_index=0.0, findings=[])


class AbstractRewriter(StyleRewriter):
    """Rewrites the abstract's sentences (the only paragraph long enough for the style pass)."""

    async def rewrite(self, label, paragraphs, feedback, content_format):
        return ({n: t.replace("We cache video at the network edge.", "We cache video at the edge.")
                 for n, t in paragraphs.items()}, Usage())


def _council():
    reviewers = [FakeReviewerModel(name, IndependentReview=council_review(), CrossReview=council_cross())
                 for name in ("a", "b")]
    return LLMReviewCouncil(reviewers, None, CouncilSettings()), reviewers


async def _run(ws, session_id, **options):
    """Start a run and answer its questions: approve the plan, accept every style rewrite."""
    await ws.workflow.start(session_id, **options)
    await ws.workflow.wait(session_id)
    while pending := [d for d in await ws.workflow.decisions(session_id, pending_only=True)
                      if d.key != "approval.final"]:
        await ws.workflow.decide(session_id, {d.id: "approve" if d.key.startswith("plan") else "accept"
                                              for d in pending})
        await ws.workflow.wait(session_id)
    return await ws.workflow.latest(session_id)


async def _result(ws, session_id, version_id, family):
    [found] = [r for r in await ws.workflow.ledger(session_id, version_id) if r.check_family == family]
    return found


async def test_a_pass_is_not_reused_after_an_edit(make_workspace):
    council, reviewers = _council()
    engine = RecordingEngine()
    humaniser = StyleHumaniser(AbstractRewriter(), NoMeaningCheck(), StyleRules(length_low=0.5))
    ws = make_workspace(council=council, similarity=engine, humaniser=humaniser)
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)

    run = await _run(ws, session.id, humanisation=True)
    assert "clearer wording in" in run.stage("humanisation").summary  # the abstract was rewritten
    candidate = run.stage("formatting").version_id

    # the baseline (V1) passed the review — the abstract changed since, so the council reviews again
    assert (await _result(ws, session.id, original.id, CheckFamily.REVIEW)).status == LedgerStatus.PASSED
    review = await _result(ws, session.id, candidate, CheckFamily.REVIEW)
    assert review.details["reused"] is False and review.details["reviewed_version_id"] == candidate
    assert [len(r.asked("IndependentReview")) for r in reviewers] == [2, 2]

    # plagiarism: the whole paper at the baseline, then only the part whose wording changed
    assert engine.calls == [None, ["abstract"]]
    similarity = await _result(ws, session.id, candidate, CheckFamily.SIMILARITY)
    assert similarity.status == LedgerStatus.PASSED
    assert (similarity.details["checked_parts"], similarity.details["reused_from"]) == (["abstract"], original.id)
    assert "re-checked 1 changed part(s)" in run.stage("final_validation").summary


async def test_without_an_edit_earlier_results_carry_and_no_model_is_asked_again(make_workspace):
    council, reviewers = _council()
    engine = RecordingEngine()
    ws = make_workspace(council=council, similarity=engine)
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)

    run = await _run(ws, session.id)
    candidate = run.stage("formatting").version_id
    assert engine.calls == [None]  # formatting changed no wording: no second plagiarism check
    similarity = await _result(ws, session.id, candidate, CheckFamily.SIMILARITY)
    assert similarity.status == LedgerStatus.PASSED
    assert similarity.summary.startswith(f"No wording changed since V{original.number}'s check")
    assert [len(r.asked("IndependentReview")) for r in reviewers] == [1, 1]
    summary = run.stage("final_validation").summary
    assert f"carried from V{original.number}" in summary and "reused — only the layout changed" in summary


def _paper(**changes) -> Manuscript:
    base = Manuscript(content_format="plain", title="T", authors=["A"], affiliations=["U"], abstract="Abs.",
                      keywords=["k"], references=["R1"],
                      sections=[Section(heading="Intro", source_heading="Intro", level=1, content="Text.")])
    return base.model_copy(update=changes)


def test_impact_sorts_changes_by_what_they_can_affect():
    before = _paper()
    assert impact(before, _paper()).none
    words = impact(before, _paper(abstract="New.", sections=[
        Section(heading="Intro", source_heading="Intro", level=1, content="Other.")]))
    assert words.wording == ("abstract", "section:Intro") and words.content and not words.layout
    assert words.describe() == "the abstract and the “Intro” section changed"
    people = impact(before, _paper(affiliations=["Other U"]))
    assert people.people == ("affiliations",) and not people.wording and people.content
    refs = impact(before, _paper(references=["R2"]))
    assert refs.references and refs.content
    layout = impact(before, _paper(preamble="\\usepackage{x}"))
    assert layout.layout and not layout.content
    assert impact(before, _paper(), same_template=False).layout


def test_the_review_fingerprint_ignores_layout_only_settings(catalog):
    paper = _paper()
    requirements = catalog.resolve("ieee")
    one_column = requirements.model_copy(update={"layout": requirements.layout.model_copy(update={"columns": 1})})
    assert content_hash(paper, one_column) == content_hash(paper, requirements)
    shorter = requirements.model_copy(update={"limits": requirements.limits.model_copy(update={"max_words": 1234})})
    assert content_hash(paper, shorter) != content_hash(paper, requirements)
    assert content_hash(_paper(abstract="Edited."), requirements) != content_hash(paper, requirements)


class SearchMissesTheRewordedCopy(SimilarityEngine):
    """Baseline: the copied sentence is found by searching. After it is reworded, searching finds nothing —
    only comparing with the source flagged before still matches it."""

    name = "fake"

    def __init__(self) -> None:
        self.compared: list = []

    async def check(self, manuscript, version_id, only_parts=None):
        if only_parts is not None:
            return SimilarityReport(engine=self.name, available=True, findings=[])
        return SimilarityReport(engine=self.name, available=True, findings=[SimilarityFinding(
            id="f1", part="the abstract", text="We cache video at the network edge.", source_title="Edge Survey",
            source_url="https://example.org/survey", source_text="Video is cached at the network edge.",
            score=0.95, method="exact", label="uncited")])

    async def compare(self, manuscript, version_id, only_parts, sources):
        self.compared.append((only_parts, [(s.title, s.url, s.text) for s in sources]))
        return [SimilarityFinding(id="f2", part="the abstract", text="We cache video at the edge.",
                                  source_title="Edge Survey", score=0.9, method="paraphrase", label="uncited")]


async def test_a_reworded_copy_is_compared_with_the_source_it_was_flagged_against(make_workspace):
    engine = SearchMissesTheRewordedCopy()
    humaniser = StyleHumaniser(AbstractRewriter(), NoMeaningCheck(), StyleRules(length_low=0.5))
    ws = make_workspace(similarity=engine, humaniser=humaniser)
    session = await ws.sessions.create(journal_id="generic")
    await ws.intake.add_text(session.id, PAPER)

    await ws.workflow.start(session.id, humanisation=True)
    await ws.workflow.wait(session.id)
    while pending := [d for d in await ws.workflow.decisions(session.id, pending_only=True)
                      if d.key not in ("approval.final", "final.escalate")]:
        await ws.workflow.decide(session.id, {d.id: "approve" if d.key.startswith("plan") else
                                              "rewrite" if d.key.startswith("finding:") else "accept" for d in pending})
        await ws.workflow.wait(session.id)
    run = await ws.workflow.latest(session.id)

    # the sentence was only reworded (here by the style pass): searching again misses it, the direct comparison doesn't
    assert engine.compared == [(["abstract"], [("Edge Survey", "https://example.org/survey",
                                                "Video is cached at the network edge.")])]
    similarity = await _result(ws, session.id, run.stage("formatting").version_id, CheckFamily.SIMILARITY)
    assert similarity.status == LedgerStatus.FAILED
    assert [f["text"] for f in similarity.details["flagged"]] == ["We cache video at the edge."]
    assert similarity.details["earlier_sources"] == ["Edge Survey"]
