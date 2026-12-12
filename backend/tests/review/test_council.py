"""The LLM Council: independent reviews → anonymised cross-review → aggregation → synthesis (fake models)."""

import pytest

from app.documents.models import Manuscript, Section
from app.review import CouncilSettings, LLMReviewCouncil, ReviewInput, UnavailableReviewCouncil, content_hash
from app.review.context import match_section, paper_text, section_names
from app.review.models import WHOLE_PAPER, MergedIssue, Synthesis
from app.review.rubric import CRITERIA, ORDER
from tests.stubs import FakeReviewerModel, council_cross, council_review

QUOTE = "We cache popular video segments at the edge"
PAPER = Manuscript(
    content_format="plain", title="Edge Caching for Video", abstract=f"{QUOTE} to cut latency.",
    keywords=["caching", "video"],
    sections=[Section(heading="Introduction", source_heading="1 Introduction", content="Video is big [1]."),
              Section(heading="Methods", source_heading="2 Methods", content=f"{QUOTE}. We use LRU."),
              Section(heading="Results", source_heading="3 Results", content="Latency fell by 20%.")],
    references=["A. B, Caching, 2020."],
)


def _input(catalog, manuscript=PAPER, **kwargs):
    return ReviewInput(manuscript=manuscript, requirements=catalog.resolve("generic"), session_id="s1",
                       version_id="v1", **kwargs)


def _issue(**kwargs):
    return {"severity": "minor", "criterion": "methodology", "section": "Methods", "problem": "Vague.",
            "suggestion": "Say more.", **kwargs}


def _council(*reviewers, synthesizer=None, **settings):
    return LLMReviewCouncil(list(reviewers), synthesizer, CouncilSettings(**settings))


# ── scores ────────────────────────────────────────────────────

async def test_scores_are_averaged_after_cross_review_and_reviewers_stay_anonymous(catalog):
    a = FakeReviewerModel("model-a", IndependentReview=council_review(), CrossReview=council_cross())
    b = FakeReviewerModel("model-b", IndependentReview=council_review(), CrossReview=council_cross())
    c = FakeReviewerModel("model-c", IndependentReview=council_review({"methodology": 1}),
                          CrossReview=council_cross({"methodology": 3}))
    report = await _council(a, b, c).review(_input(catalog))

    assert report.available and [r.letter for r in report.reviewers] == ["A", "B", "C"]
    assert [r.status for r in report.reviewers] == ["ok", "ok", "ok"]
    assert [c.id for c in report.criteria] == ORDER
    method = next(x for x in report.criteria if x.id == "methodology")
    assert (method.initial_scores, method.scores, method.score, method.spread) == (
        {"A": 4, "B": 4, "C": 1}, {"A": 4, "B": 4, "C": 3}, 3.67, 1)
    assert "after cross-review" in method.rationales["C"]
    assert report.overall == pytest.approx((9 * 4 + 3.67) / 10, abs=0.01) and report.passed
    formatting = report.criteria[0]
    assert formatting.assessed_by == "formatting checks" and formatting.score is None
    assert report.content_hash == content_hash(PAPER, catalog.resolve("generic"))

    # each reviewer sees the others only by letter, never which model wrote them
    [cross_a] = a.asked("CrossReview")
    prompt = cross_a[1].content
    assert "REVIEW BY REVIEWER B" in prompt and "REVIEW BY REVIEWER C" in prompt
    assert "YOUR OWN REVIEW (Reviewer A)" in prompt
    assert not any(name in prompt for name in ("model-a", "model-b", "model-c", "Fake"))


async def test_failed_criteria_and_disagreements(catalog):
    reviewers = [FakeReviewerModel(n, IndependentReview=council_review({"reproducibility": s}), CrossReview=council_cross())
                 for n, s in (("a", 1), ("b", 2), ("c", 5))]
    report = await _council(*reviewers).review(_input(catalog))
    [failed] = report.failed_criteria
    assert (failed.id, failed.score, failed.passed) == ("reproducibility", 2.67, False)
    assert not report.passed
    [dispute] = report.disagreements
    assert (dispute.criterion, dispute.scores) == ("reproducibility", {"A": 1, "B": 2, "C": 5})
    assert report.headline().startswith("Council score") and "reproducibility (2.7)" in report.headline()


# ── issues ────────────────────────────────────────────────────

async def test_issues_get_consensus_sections_and_checked_evidence(catalog):
    a = FakeReviewerModel("a", IndependentReview=council_review(issues=[
        _issue(severity="major", section="2 Methods", evidence=QUOTE, problem="No cache sizes."),
        _issue(section="Results", problem="A weak claim."),
    ]), CrossReview=council_cross(verdicts=[("B1", "confirm")]))
    b = FakeReviewerModel("b", IndependentReview=council_review(issues=[
        _issue(section="the discussion section", evidence="a sentence the paper does not have", problem="Odd."),
    ]), CrossReview=council_cross(verdicts=[("A1", "confirm"), ("A2", "reject"), ("B1", "reject")]))
    c = FakeReviewerModel("c", IndependentReview=council_review(issues=[
        _issue(section="Methods", problem="Cache size missing."),
    ]), CrossReview=council_cross(verdicts=[("A2", "reject"), ("B1", "reject")], missed=[_issue(criterion="literature", section="Introduction")]))
    synthesizer = FakeReviewerModel("chair", Synthesis=Synthesis(
        summary="Promising but thin.", strengths=["Clear motivation"], suggestions=["Report cache sizes."],
        issues=[MergedIssue(source_ids=["A1", "C1", "Z9"], severity="minor", criterion="methodology",
                            section="Methods", problem="Cache sizes are not reported.", suggestion="Report them.")]))
    report = await _council(a, b, c, synthesizer=synthesizer).review(_input(catalog))

    assert report.dismissed_issues == 1  # A2: rejected by B and C, supported only by A
    first = report.issues[0]
    assert (first.id, first.severity, first.sources, first.raised_by, first.confirmed_by) == (
        "I1", "major", ["A1", "C1"], ["A", "C"], ["B"])  # merged; a major source keeps it major
    assert (first.section, first.evidence, first.evidence_found) == ("Methods", QUOTE, True)
    rest = {i.sources[0]: i for i in report.issues[1:]}
    assert set(rest) == {"B1", "C2"}  # the synthesis left them out: kept as they are
    assert (rest["B1"].section, rest["B1"].evidence_found, rest["B1"].rejected_by) == (WHOLE_PAPER, False, ["C"])
    assert (rest["C2"].criterion, rest["C2"].section) == ("literature", "Introduction")  # a missed issue
    assert report.summary == "Promising but thin." and report.synthesized_by == "Fake (chair)"


# ── degrading instead of failing ──────────────────────────────

async def test_a_reviewer_that_fails_is_left_out(catalog):
    good = [FakeReviewerModel(n, IndependentReview=council_review(), CrossReview=council_cross()) for n in "ac"]
    broken = FakeReviewerModel("b", IndependentReview=RuntimeError("quota exceeded"))
    report = await _council(good[0], broken, good[1]).review(_input(catalog))
    assert report.available and report.overall == 4.0
    assert [r.status for r in report.reviewers] == ["ok", "failed", "ok"]
    assert any("Reviewer B" in note and "out of quota" in note for note in report.limitations)
    assert "REVIEW BY REVIEWER B" not in good[0].asked("CrossReview")[0][1].content


async def test_too_few_reviewers_means_no_review(catalog):
    a = FakeReviewerModel("a", IndependentReview=council_review())
    b = FakeReviewerModel("b", IndependentReview=RuntimeError("down"))
    report = await _council(a, b).review(_input(catalog))
    assert not report.available and report.overall is None and report.passed is None
    assert report.headline().startswith("Not reviewed — Only 1 of 2 reviewers answered")
    assert not await_called(a, "CrossReview")


def await_called(model, schema_name):
    return bool(model.asked(schema_name))


async def test_a_missing_cross_review_or_synthesis_is_worked_around(catalog):
    a = FakeReviewerModel("a", IndependentReview=council_review({"novelty": 2}, issues=[_issue()]),
                          CrossReview=RuntimeError("timeout"))
    b = FakeReviewerModel("b", IndependentReview=council_review({"novelty": 2}), CrossReview=council_cross())
    chair = FakeReviewerModel("chair", Synthesis=RuntimeError("synthesis down"))
    report = await _council(a, b, synthesizer=chair).review(_input(catalog))
    assert [r.status for r in report.reviewers] == ["no_cross_review", "ok"]
    assert report.summary.startswith("2 reviewers gave the paper an overall") and "novelty and contribution (2.0)" in report.summary
    assert [i.id for i in report.issues] == ["I1"] and report.suggestions == ["Say more."]
    assert report.strengths == ["Clear motivation"] and report.synthesized_by == ""
    assert any("synthesis model did not answer" in note for note in report.limitations)


async def test_cross_review_and_synthesis_stop_at_the_token_budget(catalog):
    a, b = (FakeReviewerModel(n, IndependentReview=council_review(), CrossReview=council_cross()) for n in "ab")
    chair = FakeReviewerModel("chair", Synthesis=Synthesis(summary="x"))
    report = await _council(a, b, synthesizer=chair, token_budget=0).review(_input(catalog))
    assert report.available and not a.asked("CrossReview") and not chair.asked("Synthesis")
    assert any("token budget" in note for note in report.limitations)


async def test_an_unavailable_council_says_why(catalog):
    report = await UnavailableReviewCouncil("No reviewer model has an API key configured.").review(_input(catalog))
    assert not report.available and report.headline() == (
        "Not reviewed — No reviewer model has an API key configured.")


# ── what reviewers read ───────────────────────────────────────

def test_a_long_paper_is_shortened_per_section():
    long = PAPER.model_copy(update={"sections": [
        Section(heading=f"Part {i}", source_heading=f"Part {i}", content=("word " * 3000).strip()) for i in range(5)]})
    text, shortened = paper_text(long, 8000)
    assert shortened and len(text) < 9000
    assert all(f"SECTION “Part {i}”" in text for i in range(5)) and "characters of this section omitted" in text
    assert paper_text(PAPER, 10_000) == (paper_text(PAPER, 10**9)[0], False)


def test_sections_are_matched_loosely():
    names = section_names(PAPER)
    assert names[:3] == ["title", "abstract", "keywords"] and names[-2:] == ["references", WHOLE_PAPER]
    assert [match_section(n, names) for n in ("2 Methods", "the methods section", "METHODS", "Results and analysis",
                                              "Abstract", "Appendix B", "")] == [
        "Methods", "Methods", "Methods", "Results", "abstract", WHOLE_PAPER, WHOLE_PAPER]


def test_the_content_hash_follows_the_text_and_the_requirements(catalog):
    generic = catalog.resolve("generic")
    same = content_hash(PAPER, generic)
    assert content_hash(PAPER.model_copy(update={"preamble": "% layout only"}), generic) == same
    assert content_hash(PAPER.model_copy(update={"abstract": "Changed."}), generic) != same
    assert content_hash(PAPER, catalog.resolve("generic", None, {"limits": {"max_pages": 4}})) != same
    assert len(CRITERIA) == 10 and len(ORDER) == 11  # the 11 criteria: 10 by the council + formatting


async def test_each_reviewer_reads_the_paper_within_its_own_budget(catalog):
    from app.review import CouncilMember

    long = PAPER.model_copy(update={"sections": [
        Section(heading=f"Part {i}", source_heading=f"Part {i}", content=("word " * 2000).strip()) for i in range(3)]})
    roomy = FakeReviewerModel("roomy", IndependentReview=council_review(), CrossReview=council_cross())
    small = FakeReviewerModel("small", IndependentReview=council_review(), CrossReview=council_cross())
    report = await _council(roomy, CouncilMember(small, max_paper_chars=6000)).review(_input(catalog, long))
    read = {m.name: len(m.asked("IndependentReview")[0][1].content) for m in (roomy, small)}
    assert read["roomy"] > 30_000 > 8000 > read["small"]
    assert report.limitations == ["Reviewer B read a shortened text of about 6,000 characters "
                                  "(every section, each cut to its share)."]
    # the cross-review restates only the title and abstract, not the whole paper again
    assert len(roomy.asked("CrossReview")[0][1].content) < 8000


@pytest.mark.parametrize("error, reason", [
    (RuntimeError("Error code: 413 - {'error': {'message': 'Request too large ... org_123 ... tokens per minute'}}"),
     "the request was larger than the provider allows per minute"),
    (RuntimeError("Error code: 429 - rate limit reached for org_123"), "rate-limited or out of quota at the provider"),
    (RuntimeError("Error code: 404 - {'code': 'model_not_found'}"), "the model is not available to this API key"),
])
async def test_provider_errors_are_reported_plainly(catalog, error, reason):
    good = FakeReviewerModel("a", IndependentReview=council_review(), CrossReview=council_cross())
    other = FakeReviewerModel("c", IndependentReview=council_review(), CrossReview=council_cross())
    report = await _council(good, FakeReviewerModel("b", IndependentReview=error), other).review(_input(catalog))
    assert report.reviewers[1].note == reason and "org_123" not in str(report.model_dump())


def test_criteria_named_loosely_are_mapped():
    from app.review.rubric import GENERAL, criterion_id
    assert [criterion_id(v) for v in ("methodology", "Methodological rigour", "rigour", "Reproducibility ",
                                      "journal-suitability", "formatting compliance", "clarity")] == [
        "methodology", "methodology", "methodology", "reproducibility", "suitability", "formatting", GENERAL]


def test_short_evidence_counts_when_it_occurs():
    from app.review.context import evidence_found
    paper = paper_text(PAPER, 10**9)[0]
    assert evidence_found("Latency fell by 20%.", paper) and evidence_found("“We use LRU.”", paper)
    assert not evidence_found("We use FIFO.", paper) and not evidence_found("  ", paper)


def test_subsections_are_shown_as_parts_of_their_section():
    nested = PAPER.model_copy(update={"sections": [
        Section(heading="Methodology", source_heading="3 Methodology", content=""),
        Section(heading="Data", source_heading="3.1 Data", level=2, content="Hourly load from 42 buildings."),
        Section(heading="Results", source_heading="4 Results", content="")]})
    text = paper_text(nested, 10**9)[0]
    assert "SECTION “3 Methodology”:\n(no text of its own: its content is in the subsections that follow)" in text
    assert "SUBSECTION “3.1 Data” (part of the section above):\nHourly load from 42 buildings." in text
    assert "SECTION “4 Results”:\n\n" in text + "\n"  # an empty section with no subsections stays empty
