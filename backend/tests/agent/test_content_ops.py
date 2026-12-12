"""Content operations end to end (fake LLM): new sections/paragraphs/references, removals, safe ordering."""

import pytest

from app.agent.content_ops import ContentEditor, ContentOpError, order_operations, paper_context
from app.agent.instructions import ContentOperation as Op
from app.documents.models import Manuscript, Section
from tests.stubs import FakeAssistant


def _paper() -> Manuscript:
    rows = [("Introduction", 1, "Intro one [1].\n\nIntro two."), ("Method", 1, "Method text [2]."),
            ("Dataset", 2, "Data text."), ("Results", 1, "Results [3].")]
    return Manuscript(
        content_format="plain", title="Edge Caching", authors=["Jane Doe"], affiliations=["Uni, India"],
        abstract="Short abstract.", keywords=["caching"],
        sections=[Section(heading=h, source_heading=h, level=lv, content=c) for h, lv, c in rows],
        references=["A. Author, First, 2020.", "B. Author, Second, 2021.", "C. Author, Third, 2022.", "D, Unused, 2023."],
    )


@pytest.fixture
def assistant():
    return FakeAssistant()


@pytest.fixture
def editor(assistant):
    return ContentEditor(assistant, context_chars=10_000)


async def test_add_section_after_a_section_and_its_subsections(editor, assistant):
    paper = _paper()
    edited, edit = await editor.apply(paper, Op(op="add_section", part="section:1", heading="Limitations",
                                                instruction="the limits of the method"))
    assert [s.heading for s in edited.sections] == ["Introduction", "Method", "Dataset", "Limitations", "Results"]
    assert edited.sections[3].content == "New text about the limits of the method [1]."
    assert edit.title == "Added a new section “Limitations” after the “Method” section"
    assert (edit.before, edit.part) == ("", "the “Limitations” section")
    assert any("review it" in w for w in edit.warnings)
    what, _, context = assistant.writes[0]
    assert "“Limitations”" in what and "[3] C. Author, Third, 2022." in context  # the paper is read-only context


async def test_add_paragraph_at_the_end_of_a_section(editor):
    edited, edit = await editor.apply(_paper(), Op(op="add_paragraph", part="section:0", instruction="motivation"))
    assert edited.sections[0].content == "Intro one [1].\n\nIntro two.\n\nNew text about motivation [1]."
    assert edit.part == "paragraph 3 of the “Introduction” section"


async def test_new_text_citing_a_missing_reference_is_flagged(editor):
    class Inventive(FakeAssistant):
        async def write(self, what, instruction, paper, content_format):
            return "A claim [9]. [TODO: add the sample size]"

    edited, edit = await ContentEditor(Inventive(), 10_000).apply(_paper(), Op(op="add_paragraph", part="section:3"))
    assert any("[9], which is not in the reference list" in w for w in edit.warnings)
    assert any("1 [TODO] placeholder" in w for w in edit.warnings)


async def test_add_reference_uses_only_the_given_details(editor, assistant):
    details = "Vaswani et al., Attention Is All You Need, NeurIPS 2017"
    edited, edit = await editor.apply(_paper(), Op(op="add_reference", instruction=details))
    assert edited.references[-1] == f"Formatted: {details}" and edit.title == "Added reference [5]"
    assert assistant.references[0] == (details, _paper().references[:3])  # styled like the existing entries
    with pytest.raises(ContentOpError, match="details"):
        await editor.apply(_paper(), Op(op="add_reference", instruction=" "))


async def test_rewrite_one_reference(editor):
    edited, edit = await editor.apply(_paper(), Op(op="rewrite", part="reference:2", instruction="fix it"))
    assert edited.references[1] == "B. AUTHOR, SECOND, 2021." and edited.references[0] == _paper().references[0]
    assert edit.title == "Edited reference [2]"


async def test_removing_a_cited_reference_is_refused_with_where(editor):
    with pytest.raises(ContentOpError, match=r"reference \[3\] is cited in paragraph 1 of the “Results” section"):
        await editor.apply(_paper(), Op(op="remove", part="reference:3"))


async def test_removing_an_uncited_reference(editor):
    paper = _paper().model_copy(update={"references": [*_paper().references, "E, Last, 2024."]})
    paper = paper.model_copy(update={"sections": [*paper.sections[:3], Section(
        heading="Results", source_heading="Results", content="Results [3] and [5].")]})
    edited, edit = await editor.apply(paper, Op(op="remove", part="reference:4"))
    assert len(edited.references) == 4 and edited.sections[3].content == "Results [3] and [4]."
    assert "renumbered ([5] → [4])" in edit.title


async def test_removing_sections_and_paragraphs(editor):
    edited, edit = await editor.apply(_paper(), Op(op="remove", part="section:1"))
    assert [s.heading for s in edited.sections] == ["Introduction", "Results"]
    assert edit.title == "Removed the “Method” section and its 1 subsection(s)"
    edited, edit = await editor.apply(_paper(), Op(op="remove", part="section:0", paragraph=2))
    assert edited.sections[0].content == "Intro one [1]." and edit.before == "Intro two."
    with pytest.raises(ContentOpError, match="rewrite it instead"):
        await editor.apply(_paper(), Op(op="remove", part="title"))


async def test_several_operations_keep_their_addresses(editor):
    """Each op names a part of the ORIGINAL outline; the order keeps every address valid."""
    ops = [Op(op="add_section", part="section:0", position="after", heading="Background", instruction="context"),
           Op(op="rewrite", part="section:3", instruction="louder"),
           Op(op="remove", part="section:1"),
           Op(op="add_reference", instruction="E, New, 2024")]
    paper = _paper()
    for op in order_operations(ops):
        paper, _ = await editor.apply(paper, op)
    assert [(s.heading, s.content) for s in paper.sections] == [
        ("Introduction", "Intro one [1].\n\nIntro two."),
        ("Background", "New text about context [1]."),
        ("Results", "RESULTS [3]."),
    ]
    assert paper.references[-1] == "Formatted: E, New, 2024"


def test_paper_context_is_truncated():
    assert paper_context(_paper(), 50).endswith("…[truncated]")


LEAKED = ("[{'type': 'text', 'text': '• Computing methodologies ~ Computer vision; Machine learning.', "
          "'extras': {'signature': 'EpUNCpINAVjVB3s+k8pgBRjd6Zqd31DIJg5jmlt7nP'}}]")


async def test_a_section_a_model_reply_leaked_into_is_rewritten_from_its_real_text():
    class AsTold(FakeAssistant):  # returns the passage it was shown, so only the unwrapping changes it
        async def rewrite(self, text, instruction, part, content_format):
            self.rewrites.append((part, text, instruction))
            return text

    paper = _paper().model_copy(update={"sections": [
        *_paper().sections, Section(heading="CCS Concepts", source_heading="CCS Concepts", level=1, content=LEAKED)]})
    assistant = AsTold()
    edited, _ = await ContentEditor(assistant, 10_000).apply(paper, Op(op="rewrite", part="section:4", instruction="x"))
    assert assistant.rewrites[0][1] == "• Computing methodologies ~ Computer vision; Machine learning."
    assert edited.sections[4].content == "• Computing methodologies ~ Computer vision; Machine learning."
