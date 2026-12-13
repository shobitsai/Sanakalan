"""Revision Agent (Phase 5): planning, drafting, placing accepted edits, and the revision stage in the workflow."""

from typing import Optional

import pytest

from app.agent.content_ops import ContentEditor
from app.agent.instructions import ContentOperation
from app.db.models import VersionKind
from app.documents.models import Manuscript, Section
from app.llm.structured import Usage
from app.review import CouncilSettings, LLMReviewCouncil
from app.review.models import CouncilIssue
from app.revision import (
    CITE_TOKEN, FoundSource, PlannedEdit, ProposedEdit, Reviser, RevisionApplyError, RevisionInput,
    RevisionPlanAnswer, RevisionPlanner, UnaddressedIssue, apply_edits,
)
from app.revision.citations import CitationLookup, same_title
from app.revision.reviser import (
    insert_marker, locate, new_claims, new_numbers, paper_text, resolve_part, too_large,
)
from app.similarity import SimilarityFinding
from tests.samples import PAPER
from tests.stubs import FakeAssistant, FakeReviewerModel, council_cross, council_review

M = Manuscript(
    content_format="plain", title="Load Forecasting", abstract="We forecast load. It works well.",
    keywords=["load"],
    sections=[
        Section(heading="Introduction", source_heading="1 Introduction",
                content="Campuses use energy [1].\n\nForecasts help batteries."),
        Section(heading="Methodology", source_heading="2 Methodology", content=""),
        Section(heading="Data", source_heading="2.1 Data", level=2,
                content="We use hourly data from 42 buildings.\n\nGaps were interpolated."),
        Section(heading="Results", source_heading="3 Results", content="LightGBM had 4.1% error."),
    ],
    references=["A. Author, Energy, 2020."],
)


def _edit(edit_id, op: ContentOperation, before: str, after: str, reference: str = "") -> ProposedEdit:
    return ProposedEdit(id=edit_id, source="council", title=edit_id, part=op.part, operation=op,
                        before=before, after=after, reference=reference)


# ── placing accepted edits ────────────────────────────────────

def test_accepted_edits_are_placed_exactly_and_nothing_else_changes():
    edits = [
        _edit("E1", ContentOperation(op="rewrite", part="section:2", paragraph=2), "Gaps were interpolated.",
              "Gaps shorter than three hours were interpolated."),
        _edit("E2", ContentOperation(op="add_paragraph", part="section:2", paragraph=0), "",
              "Data are available on request [TODO: repository link]."),
        _edit("E3", ContentOperation(op="add_section", part="section:3", heading="Limitations"), "",
              "One campus only."),
        _edit("E4", ContentOperation(op="rewrite", part="section:0", paragraph=1), "Campuses use energy [1].",
              f"Campuses use energy [1] {CITE_TOKEN}.", reference="B. Source, Grids, 2019."),
    ]
    revised = apply_edits(M, edits)
    data = revised.sections[2].content.split("\n\n")
    assert data == ["Data are available on request [TODO: repository link].", "We use hourly data from 42 buildings.",
                    "Gaps shorter than three hours were interpolated."]
    assert [s.heading for s in revised.sections] == ["Introduction", "Methodology", "Data", "Results", "Limitations"]
    assert revised.references == ["A. Author, Energy, 2020.", "B. Source, Grids, 2019."]
    assert revised.sections[0].content == "Campuses use energy [1] [2].\n\nForecasts help batteries."
    assert (revised.title, revised.abstract, revised.sections[3]) == (M.title, M.abstract, M.sections[3])


def test_an_edit_whose_part_is_gone_is_refused():
    with pytest.raises(RevisionApplyError, match="E1"):
        apply_edits(M, [_edit("E1", ContentOperation(op="rewrite", part="section:9"), "x", "y")])


# ── finding passages and markers ──────────────────────────────

def test_a_flagged_passage_is_found_in_its_paragraph():
    ref = locate(M, "Gaps were interpolated")
    assert (ref.part, ref.paragraph) == ("section:2", 2)
    assert locate(M, "text that is nowhere in the paper at all") is None


def test_the_citation_marker_goes_after_the_passage():
    paragraph = "Load matters. Forecasting load is hard. We help."
    assert insert_marker(paragraph, "Forecasting load is hard.") == f"Load matters. Forecasting load is hard {CITE_TOKEN}. We help."
    assert insert_marker("No match here.", "elsewhere") == f"No match here {CITE_TOKEN}."


def test_a_part_named_by_its_heading_is_understood():
    assert [resolve_part(M, p) for p in ("section:2", "[section:3]", "Abstract", "section:2.1 Data",
                                         "Results", "after 3 Results", "2.1 Data")] == [
        "section:2", "section:3", "abstract", "section:2", "section:3", "section:3", "section:2"]
    assert [resolve_part(M, p) for p in ("section:9", "after Keywords", "Discussion")] == [None, None, None]


def test_numbers_the_paper_does_not_contain_are_flagged():
    paper = paper_text(M)
    assert new_numbers(paper, "From 42 buildings, LightGBM had 4.1% error.") == []
    assert new_numbers(paper, "A grid of 7 depths, seed 1,234, the 99th percentile, in 2023 [TODO: link 99]") == [
        "7", "1,234", "99", "2023"]
    assert new_claims(paper, "A paired t‑test shows it is statistically significant (p < 0.05).") == [
        "statistically significant", "t-test", "p <"]
    assert new_claims(paper, "Significance was assessed by [TODO: a t-test]") == []


def test_a_whole_long_section_is_not_rewritten_in_one_edit():
    long = M.model_copy(update={"sections": [*M.sections[:3], M.sections[3].model_copy(update={"content": "x " * 700})]})
    assert too_large(long, ContentOperation(op="rewrite", part="section:3")) is not None
    assert too_large(long, ContentOperation(op="rewrite", part="section:3", paragraph=1)) is None
    assert too_large(M, ContentOperation(op="rewrite", part="section:3")) is None


def test_titles_must_name_the_same_work():
    assert same_title("LightGBM: A Highly Efficient Gradient Boosting Decision Tree",
                      "lightgbm a highly efficient gradient boosting decision tree")
    assert same_title("Random forests", "Random Forests.")
    assert not same_title("Random forests", "Random forests for land cover")


# ── the reviser ───────────────────────────────────────────────

class FakePlanner(RevisionPlanner):
    def __init__(self, *answers) -> None:
        self.answers, self.calls = list(answers), []

    async def plan(self, manuscript, issues, failed, max_edits):
        self.calls.append([i.id for i in issues])
        answer = self.answers[min(len(self.calls), len(self.answers)) - 1]
        return (answer(issues) if callable(answer) else answer), Usage(input_tokens=10, output_tokens=5)


class FakeLookup(CitationLookup):
    def __init__(self, found: Optional[FoundSource] = None) -> None:
        self.found, self.asked = found, []

    async def find(self, title, url=None):
        self.asked.append(title)
        return self.found


def _issue(issue_id, problem, severity="major", criterion="reproducibility", section="Data"):
    return CouncilIssue(id=issue_id, severity=severity, criterion=criterion, section=section, problem=problem,
                        suggestion="Fix it.")


def _reviser(planner, lookup=None, max_edits=6):
    assistant = FakeAssistant()
    return Reviser(planner, ContentEditor(assistant, 10_000), assistant, lookup or FakeLookup(), max_edits), assistant


async def test_council_issues_become_drafted_edits_and_the_rest_is_reported():
    planner = FakePlanner(RevisionPlanAnswer(analysis="Two fixable.", edits=[
        PlannedEdit(issue_ids=["I1", "I9"], op="add_paragraph", part="section:2", paragraph=None,
                    instruction="state data availability", rationale="Readers can find the data."),
        PlannedEdit(issue_ids=["I2"], op="rewrite", part="section:2", paragraph=2, instruction="say how long",
                    rationale="Precise."),
        PlannedEdit(issue_ids=["I2"], op="rewrite", part="section:3", instruction="again", rationale="dup"),
    ], not_addressed=[UnaddressedIssue(issue_id="I3", reason="Needs a second campus.")]))
    reviser, assistant = _reviser(planner)
    issues = [_issue("I1", "No data statement."), _issue("I2", "Gap length unclear.", "minor"),
              _issue("I3", "One campus only."), _issue("I4", "Typo.", "minor")]
    proposal = await reviser.propose(RevisionInput(manuscript=M, issues=issues))

    assert [(e.id, e.addresses, e.operation.op) for e in proposal.edits] == [
        ("E1", ["I1"], "add_paragraph"), ("E2", ["I2"], "rewrite")]  # unknown I9 dropped; I2 not edited twice
    assert proposal.edits[0].after.startswith("New text about state data availability Use only what the paper")
    assert proposal.edits[1].before == "Gaps were interpolated." and proposal.edits[1].after == "GAPS WERE INTERPOLATED."
    assert proposal.edits[0].issues == ["I1: No data statement."]
    assert [(n.id, n.reason) for n in proposal.not_addressed] == [
        ("I3", "Needs a second campus."), ("I4", "No edit was planned for it in this round.")]
    assert (proposal.input_tokens, proposal.output_tokens) == (10, 5)


async def test_edits_on_the_same_text_are_not_proposed_twice():
    planner = FakePlanner(RevisionPlanAnswer(analysis="", edits=[
        PlannedEdit(issue_ids=["I1"], op="rewrite", part="section:2", paragraph=1, instruction="a", rationale=""),
        PlannedEdit(issue_ids=["I2"], op="rewrite", part="section:2", instruction="whole", rationale=""),
        PlannedEdit(issue_ids=["I3"], op="add_section", part="section:2", heading="Ethics", instruction="c",
                    rationale=""),
    ]))
    reviser, _ = _reviser(planner)
    proposal = await reviser.propose(RevisionInput(manuscript=M, issues=[_issue(i, i) for i in ("I1", "I2", "I3")]))
    assert [e.addresses for e in proposal.edits] == [["I1"], ["I3"]]
    assert [n.id for n in proposal.not_addressed] == ["I2"] and "already being edited" in proposal.not_addressed[0].reason


async def test_plagiarism_decisions_are_rewritten_or_cited():
    findings = [
        SimilarityFinding(id="f1", part="section “2.1 Data”", text="We use hourly data from 42 buildings.",
                          source_title="Campus Energy Data", score=0.92, method="exact"),
        SimilarityFinding(id="f2", part="the abstract", text="We forecast load.", source_title="Forecasting Load",
                          source_url="https://example.org/p", score=0.8, method="near_exact"),
        SimilarityFinding(id="f3", part="section “3 Results”", text="LightGBM had 4.1% error.",
                          source_title="X", score=0.7, method="paraphrase"),
    ]
    lookup = FakeLookup(FoundSource(title="Forecasting Load", details="Authors: C. Writer; Title: Forecasting Load"))
    reviser, assistant = _reviser(FakePlanner(), lookup)
    proposal = await reviser.propose(RevisionInput(manuscript=M, findings=findings,
                                                   decisions={"f1": "rewrite", "f2": "cite", "f3": "retain"}))
    rewrite, cite = proposal.edits
    assert (rewrite.id, rewrite.addresses, rewrite.operation.part, rewrite.operation.paragraph) == ("E1", ["f1"], "section:2", 1)
    assert rewrite.after == "WE USE HOURLY DATA FROM 42 BUILDINGS." and "92% similar" in assistant.rewrites[0][2]
    assert (cite.addresses, cite.reference) == (["f2"], "Formatted: Authors: C. Writer; Title: Forecasting Load")
    assert cite.after == f"We forecast load {CITE_TOKEN}. It works well." and not cite.warnings
    assert lookup.asked == ["Forecasting Load"]

    revised = apply_edits(M, [rewrite, cite])
    assert revised.abstract == "We forecast load [2]. It works well."
    assert revised.references[-1] == "Formatted: Authors: C. Writer; Title: Forecasting Load"


async def test_a_source_that_cannot_be_identified_is_cited_from_its_title_with_a_warning():
    finding = SimilarityFinding(id="f1", part="x", text="Forecasts help batteries.", source_title="Battery Notes",
                                score=0.9, method="exact")
    reviser, assistant = _reviser(FakePlanner())
    [cite] = (await reviser.propose(RevisionInput(manuscript=M, findings=[finding], decisions={"f1": "cite"}))).edits
    assert assistant.references[0][0] == "Title: Battery Notes"
    assert "could not be identified" in cite.warnings[0]


async def test_a_web_copy_is_cited_as_the_original_paper_with_a_note():
    finding = SimilarityFinding(id="f1", part="x", text="We forecast load.", score=1.0, method="exact",
                                source_title="【DAILY READING】Forecasting Load | blog", source_url="https://blog/x")
    lookup = FakeLookup(FoundSource(title="Forecasting Load", details="Authors: C. Writer; Title: Forecasting Load"))
    reviser, _ = _reviser(FakePlanner(), lookup)
    [cite] = (await reviser.propose(RevisionInput(manuscript=M, findings=[finding], decisions={"f1": "cite"}))).edits
    assert cite.title.startswith("Cited “Forecasting Load” in")
    assert cite.warnings == ["The passage matched a web copy of this paper (“【DAILY READING】Forecasting Load | blog”, "
                             "https://blog/x) — the reference cites the original paper instead."]


class FailingEditor(ContentEditor):
    def __init__(self) -> None:
        super().__init__(FakeAssistant(), 10_000)
        self.calls = 0

    async def apply(self, manuscript, op):
        self.calls += 1
        raise RuntimeError("429 RESOURCE_EXHAUSTED: quota")


async def test_a_model_that_fails_ends_the_round_with_reasons_not_a_crash():
    planner = FakePlanner(RevisionPlanAnswer(analysis="", edits=[
        PlannedEdit(issue_ids=["I1"], op="rewrite", part="section:0", paragraph=1, instruction="a", rationale=""),
        PlannedEdit(issue_ids=["I2"], op="rewrite", part="section:3", paragraph=1, instruction="b", rationale=""),
    ]))
    editor = FailingEditor()
    reviser = Reviser(planner, editor, FakeAssistant(), FakeLookup(), 6)
    proposal = await reviser.propose(RevisionInput(manuscript=M, issues=[_issue("I1", "a"), _issue("I2", "b")]))
    assert not proposal.edits and editor.calls == 1  # no second call once the quota is gone
    assert [n.id for n in proposal.not_addressed] == ["I1", "I2"]
    assert all("quota or rate limit" in n.reason for n in proposal.not_addressed)

    class Down(RevisionPlanner):
        async def plan(self, *_):
            raise TimeoutError("timed out")
    reviser = Reviser(Down(), editor, FakeAssistant(), FakeLookup(), 6)
    proposal = await reviser.propose(RevisionInput(manuscript=M, issues=[_issue("I1", "a")]))
    assert proposal.unavailable == "The revision model did not answer (timed out)."


# ── the stage in the workflow ─────────────────────────────────

ISSUE = {"severity": "major", "criterion": "results", "section": "3 Results", "problem": "Results are one word.",
         "evidence": "Faster.", "suggestion": "Report numbers."}


def _council(score_of):
    """Two fake reviewers whose scores depend on the paper text they are shown."""
    def review(messages):
        text = messages[-1].content
        return council_review(score_of(text), issues=[ISSUE])
    return LLMReviewCouncil([FakeReviewerModel(n, IndependentReview=review, CrossReview=council_cross())
                             for n in ("a", "b")], None, CouncilSettings())


def _results_edit(issues):
    return RevisionPlanAnswer(analysis="", edits=[
        PlannedEdit(issue_ids=[issues[0].id], op="rewrite", part="section:2", paragraph=1,
                    instruction="state the result precisely", rationale="One word is not a result."),
        PlannedEdit(issue_ids=[issues[-1].id], op="add_paragraph", part="section:3", paragraph=None,
                    instruction="a limitation", rationale="Honest scope."),
    ])


async def _to_revision(ws, session_id):
    await ws.workflow.start(session_id)
    await ws.workflow.wait(session_id)
    await _answer(ws, session_id, lambda d: "approve")  # the plan


async def _answer(ws, session_id, by):
    pending = await ws.workflow.decisions(session_id, pending_only=True)
    await ws.workflow.decide(session_id, {d.id: by(d) for d in pending})
    await ws.workflow.wait(session_id)


async def _pending(ws, session_id):
    return await ws.workflow.decisions(session_id, pending_only=True)


async def test_each_edit_is_reviewed_and_only_accepted_ones_change_the_paper(make_workspace):
    planner = FakePlanner(_results_edit)
    reviser, _ = _reviser(planner)
    ws = make_workspace(council=_council(lambda text: {"results": 2}), reviser=reviser)
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)
    await ws.workflow.start(session.id, autopilot=True)  # autopilot never accepts an edit
    await ws.workflow.wait(session.id)

    edits = await _pending(ws, session.id)
    assert [(d.key, d.kind, d.autopilot, d.recommended) for d in edits] == [
        ("edit:E1", "review_diff", False, "accept"), ("edit:E2", "review_diff", False, "accept")]
    assert edits[0].context["before"] == "Faster." and edits[0].context["after"] == "FASTER."
    assert "I1: Results are one word." in edits[0].reason and "Why: One word is not a result." in edits[0].reason

    await _answer(ws, session.id, lambda d: "accept" if d.key == "edit:E1" else "reject")
    [revised] = [v for v in await ws.versions.list(session.id) if v.kind == VersionKind.REVISED]
    assert (revised.number, revised.created_by_stage, revised.changed_sections) == (2, "revision", ["section:Results"])
    assert "E1" in revised.summary and "E2" not in revised.summary
    text = await ws.versions.manuscript(session.id, revised.id)
    before = await ws.versions.manuscript(session.id, original.id)
    assert text.sections[2].content == "FASTER." and text.sections[3] == before.sections[3]

    # still failing → one more round works from the council's report on the revised text: the results paragraph
    # needs no further change, so only the limitation is proposed again; rejecting it ends the loop
    assert [d.key for d in await _pending(ws, session.id)] == ["edit:E1"]
    assert len(planner.calls) == 2
    await _answer(ws, session.id, lambda d: "reject")
    assert [d.key for d in await _pending(ws, session.id)] == ["final.escalate"]
    run = await ws.workflow.latest(session.id)
    assert run.stage("revision").summary.startswith("You kept your text")


async def test_a_revision_that_lowers_the_score_can_be_undone(make_workspace):
    reviser, _ = _reviser(FakePlanner(_results_edit))
    ws = make_workspace(council=_council(lambda text: dict.fromkeys(("results", "language", "literature"), 3)
                                     if "FASTER" in text else {}),
                        reviser=reviser)
    session = await ws.sessions.create(journal_id="generic")
    original, _ = await ws.intake.add_text(session.id, PAPER)
    await _to_revision(ws, session.id)
    await _answer(ws, session.id, lambda d: "accept")

    [ask] = await _pending(ws, session.id)
    assert ask.key == "final.escalate" and "lower than 4.0 before the revision" in ask.prompt
    assert [o.id for o in ask.options] == ["accept", "revert"]  # the revised text still passes
    await _answer(ws, session.id, lambda d: "revert")

    assert [d.key for d in await _pending(ws, session.id)] == ["approval.final"]
    run = await ws.workflow.latest(session.id)
    candidate = await ws.versions.manuscript(session.id, run.stage("formatting").version_id)
    assert candidate.sections[2].content == "Faster."  # the text from before the revision
    assert run.stage("final_validation").runs == 2 and not run.stage("final_validation").summary.startswith("You")


async def test_a_revision_that_makes_a_passing_paper_fail_can_be_undone(make_workspace):
    reviser, _ = _reviser(FakePlanner(_results_edit))
    # before: passes at 4.0; after: one criterion at 2 → fails, although the overall drops only a little
    ws = make_workspace(council=_council(lambda text: {"results": 2} if "FASTER" in text else {}), reviser=reviser)
    session = await ws.sessions.create(journal_id="generic")
    await ws.intake.add_text(session.id, PAPER)
    await _to_revision(ws, session.id)
    await _answer(ws, session.id, lambda d: "accept")

    [ask] = await _pending(ws, session.id)
    assert ask.key == "final.escalate" and "lower than 4.0 before the revision" in ask.prompt
    assert [o.id for o in ask.options] == ["accept", "revert", "stop"]
