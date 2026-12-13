"""The plagiarism checker as the workflow's similarity engine (plagiarism.analyze is faked here)."""

import pytest

from app.documents.models import Manuscript, Section
from app.similarity.checker import PlagiarismCheckerEngine
from app.similarity.factory import build_similarity_engine
from app.similarity.models import FlaggedSource
from plagiarism.models import Evidence, FinalReport, MatchResult

COPIED = "We explicitly reformulate the layers as learning residual functions with reference to the layer inputs."
REWORDED = "Our framework makes it far easier to train networks that are much deeper than earlier ones."
OWN = "The weather station logged mild temperatures in the valley for the whole of the test week."

PAPER = Manuscript(
    content_format="plain", title="Residual Learning for Deep Networks",
    abstract=f"{REWORDED} We evaluate it on image recognition benchmarks with many layers.",
    sections=[Section(heading="Method", source_heading="2 Method", content=f"{COPIED} {OWN}"),
              Section(heading="Results", source_heading="3 Results", content=OWN + " It changed little.")],
    references=['K. He et al., "Deep residual learning for image recognition," in Proc. CVPR, 2016.'],
)


def source(title, *evidence, flagged=True, score=0.95):
    return MatchResult(source_text="", matched_paper_title=title, matched_paper_url="https://example.org/x",
                       matched_paper_abstract="Their abstract.", similarity_score=score, is_flagged=flagged,
                       evidence=list(evidence), verdict="copied" if flagged else "related")


def pair(passage, lexical, semantic, source_passage="their sentence"):
    return Evidence(upload_passage=passage, source_passage=source_passage, lexical_score=lexical,
                    semantic_score=semantic)


class FakeAnalyze:
    def __init__(self, report=None, error=None):
        self.report, self.error, self.texts = report, error, []

    def __call__(self, *, text, task_id, on_status):
        self.texts.append(text)
        if self.error:
            raise self.error
        return self.report


async def test_flagged_sentences_become_findings_in_the_part_they_are_in():
    analyze = FakeAnalyze(FinalReport(
        task_id="v", plagiarism_percent=42.0, text_match_percent=18.5, final_judgement="Two sentences are copied.",
        verified_sources=[
            source("Deep Residual Learning for Image Recognition",
                   pair(COPIED, 0.97, 0.99), pair(REWORDED, 0.1, 0.91),
                   pair("A claim Claude wrote, not in the paper at all.", 0.0, 0.95),  # not placeable
                   pair(OWN, 0.05, 0.40)),                                              # below both thresholds
            source("An unrelated survey", pair(OWN, 0.0, 0.99), flagged=False),         # not flagged
        ]))
    report = await PlagiarismCheckerEngine(analyze).check(PAPER, "v1")

    assert report.available and report.engine == "plagiarism-checker"
    assert (report.similarity_index, report.plagiarism_percent, report.summary) == (0.185, 42.0, "Two sentences are copied.")
    copied, reworded = report.findings
    assert (copied.part, copied.method, copied.text, copied.score) == ("section “Method”", "exact", COPIED, 0.99)
    assert (reworded.part, reworded.method) == ("the abstract", "paraphrase")
    # the source is in the paper's references: cited, but too close — the author may just need quotes
    assert {f.label for f in report.findings} == {"cited_too_close"} and len(report.flagged) == 2
    assert "Method\n" + COPIED in analyze.texts[0]
    # every source compared is kept for the plagiarism report, flagged or not
    assert [(s.title, s.flagged, s.verdict) for s in report.sources] == [
        ("Deep Residual Learning for Image Recognition", True, "copied"), ("An unrelated survey", False, "related")]


async def test_a_re_check_sends_only_the_changed_parts_with_the_title_and_abstract_for_context():
    analyze = FakeAnalyze(FinalReport(task_id="v", verified_sources=[
        source("A blog post", pair(REWORDED, 0.8, 0.95), pair(OWN, 0.8, 0.95))]))
    report = await PlagiarismCheckerEngine(analyze).check(PAPER, "v2", only_parts=["section:Results"])

    sent = analyze.texts[0]
    assert "Results\n" in sent and "Abstract\n" in sent and "Method\n" not in sent
    [finding] = report.findings  # the abstract was context only: its match isn't reported again
    assert (finding.part, finding.label) == ("section “Results”", "uncited")


async def test_a_same_idea_source_with_no_matching_sentence_is_one_finding_for_the_whole_paper():
    analyze = FakeAnalyze(FinalReport(task_id="v", verified_sources=[source("The same idea, renamed")]))
    [finding] = (await PlagiarismCheckerEngine(analyze).check(PAPER, "v1")).findings
    assert (finding.part, finding.method, finding.text) == ("the paper as a whole", "idea", PAPER.abstract)


async def test_a_failure_is_recorded_as_not_run_and_never_stops_the_workflow():
    report = await PlagiarismCheckerEngine(FakeAnalyze(error=RuntimeError("Claude is not connected."))).check(PAPER, "v1")
    assert not report.available and report.limitations == [
        "The plagiarism check did not run: Claude is not connected."]
    short = Manuscript(content_format="plain", title="Tiny", abstract="Too short.")
    assert "too little text" in (await PlagiarismCheckerEngine(FakeAnalyze()).check(short, "v1")).limitations[0]


@pytest.mark.parametrize(("backend", "engine"), [("none", "none"), ("checker", "plagiarism-checker")])
def test_chosen_in_settings(make_settings, backend, engine):
    assert build_similarity_engine(make_settings(SIMILARITY__BACKEND=backend)).name == engine


async def test_changed_parts_are_compared_directly_with_sources_flagged_before():
    seen = []

    def aligner(texts, source_text, semantic_min=None):
        seen.append((texts, source_text, semantic_min))
        if semantic_min is None:  # the source's full text: nothing more there
            return []
        # against the flagged passage itself, a reworded copy at 0.8 counts (below the open-search bar of 0.87)
        return [pair(REWORDED, 0.1, 0.80, "their sentence"), pair(OWN, 0.0, 0.3)]

    engine = PlagiarismCheckerEngine(FakeAnalyze(), aligner=aligner, fetcher=lambda title, url: "Their full text.")
    sources = [FlaggedSource(title="Deep Residual Learning", url="https://example.org/resnet", text="Their passage."),
               FlaggedSource(title="Deep Residual Learning", url="https://example.org/resnet", text="Another one.")]
    [finding] = await engine.compare(PAPER, "v3", ["abstract"], sources)

    assert (finding.part, finding.method, finding.text, finding.source_title) == (
        "the abstract", "paraphrase", REWORDED, "Deep Residual Learning")
    # per source: its flagged passages (lower bar), then its full text (usual bar) — the changed parts only
    assert seen == [([PAPER.abstract], "Their passage.\nAnother one.", 0.70),
                    ([PAPER.abstract], "Their full text.", None)]
    assert await engine.compare(PAPER, "v3", ["abstract"], []) == []
