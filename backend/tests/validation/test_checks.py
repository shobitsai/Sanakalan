"""Each check on its own: passes on a compliant paper, fails with a useful finding otherwise."""

import pytest

from app.documents.models import Section
from app.validation.checks.build import CompilesCheck, MissingFilesCheck, OverfullBoxesCheck, UnresolvedReferencesCheck
from app.validation.checks.citations import (
    CitationOrderCheck, CitationsResolveCheck, CitationStyleCheck, ReferencesCitedCheck,
)
from app.validation.checks.content import ContentPreservedCheck
from app.validation.checks.front_matter import (
    AbstractCheck, AuthorsCheck, HighlightsCheck, KeywordsCheck, SubjectClassificationCheck, TitleCheck,
)
from app.validation.checks.layout import (
    AnonymityCheck, BodyFontSizeCheck, ColumnsCheck, DocumentClassCheck, LineNumbersCheck, PaperSizeCheck,
)
from app.validation.checks.limits import FloatLimitCheck, PageLimitCheck, WordLimitCheck
from app.validation.checks.statements import MandatoryStatementsCheck
from app.validation.checks.structure import RequiredSectionsCheck, SectionOrderCheck
from tests.validation.conftest import compiled, pdf_facts


def passes(check, ctx) -> bool:
    return all(f.passed for f in check.run(ctx))


def failures(check, ctx):
    return [f for f in check.run(ctx) if not f.passed]


# ── build ─────────────────────────────────────────────────────

def test_build_checks(make_ctx):
    assert passes(CompilesCheck(), make_ctx())
    broken = make_ctx(result=compiled(False, "./paper.tex:7: Undefined control sequence.\n! LaTeX Error: File `sn-jnl.cls' not found."))
    [first, *_] = failures(CompilesCheck(), broken)
    assert first.location == "line 7"
    assert failures(MissingFilesCheck(), broken)[0].actual == "sn-jnl.cls"
    log = "LaTeX Warning: Citation `x' on page 1 undefined.\n" + "Overfull \\hbox (1pt too wide)\n" * 9
    assert failures(UnresolvedReferencesCheck(), make_ctx(result=compiled(True, log)))
    assert failures(OverfullBoxesCheck(), make_ctx(result=compiled(True, log)))[0].actual == "9"


# ── layout ────────────────────────────────────────────────────

def test_document_class_and_options(make_ctx):
    assert passes(DocumentClassCheck(), make_ctx("ieee", "conference"))
    wrong = make_ctx("ieee", "conference", latex=r"\documentclass[journal]{article}")
    assert {f.message for f in failures(DocumentClassCheck(), wrong)} == {
        "Wrong document class.", "Required class options are missing."}


def test_measured_layout(make_ctx):
    assert passes(ColumnsCheck(), make_ctx("ieee")) and passes(BodyFontSizeCheck(), make_ctx("ieee"))
    one_column = make_ctx("ieee", pdf=pdf_facts(narrow_block_ratio=0.1, body_font_size=10.0))
    assert failures(ColumnsCheck(), one_column)[0].actual == "1 column(s)"
    big_font = make_ctx("ieee", pdf=pdf_facts(narrow_block_ratio=0.9, body_font_size=12.0))
    assert failures(BodyFontSizeCheck(), big_font)[0].expected == "10 pt"


def test_paper_size_only_when_template_controls_geometry(make_ctx):
    assert not PaperSizeCheck().applies(make_ctx("ieee"))  # IEEEtran owns its geometry
    letter = make_ctx("generic", pdf=pdf_facts(page_width_pt=612, page_height_pt=792))
    assert failures(PaperSizeCheck(), letter)[0].message == "Page size is not a4."


def test_submission_mode(make_ctx):
    assert passes(LineNumbersCheck(), make_ctx("elsevier"))
    assert failures(LineNumbersCheck(), make_ctx("elsevier", latex=r"\documentclass{elsarticle}"))
    blind = {"submission": {"double_blind": True}}
    exposed = make_ctx("generic", overrides=blind, pdf=pdf_facts("Paper by Jane Doe"))
    assert [f.message for f in failures(AnonymityCheck(), exposed)] == ["Author name 'Jane Doe' is visible."]
    assert not AuthorsCheck().applies(make_ctx("generic", overrides=blind))


# ── structure ─────────────────────────────────────────────────

def test_required_sections_accept_aliases(make_ctx):
    assert passes(RequiredSectionsCheck(), make_ctx("generic"))  # 'Materials and Methods' = Methodology
    missing = make_ctx("generic", sections=[Section(heading="Introduction", source_heading="1", content="x")])
    assert {f.expected for f in failures(RequiredSectionsCheck(), missing)} == {"Methodology", "Results", "Conclusion"}
    no_refs = make_ctx("generic", references=[])
    assert [f.expected for f in failures(RequiredSectionsCheck(), no_refs)] == ["References"]


def test_section_order(make_ctx, manuscript):
    swapped = [manuscript.sections[0], manuscript.sections[2], manuscript.sections[1], manuscript.sections[3]]
    [finding] = failures(SectionOrderCheck(), make_ctx("generic", sections=swapped))
    assert finding.message == "'Results' appears before 'Methodology'."


# ── front matter ──────────────────────────────────────────────

def test_title_and_abstract(make_ctx):
    assert passes(TitleCheck(), make_ctx()) and failures(TitleCheck(), make_ctx(title=""))
    assert passes(AbstractCheck(), make_ctx("ieee"))  # 175 words within 150–250
    long_abstract = make_ctx("ieee", abstract="word " * 300)
    [finding] = failures(AbstractCheck(), long_abstract)
    assert (finding.expected, finding.actual, finding.fix_hint) == ("150–250 words", "300 words", "Shorten the abstract.")


def test_keywords_count(make_ctx):
    assert passes(KeywordsCheck(), make_ctx("springer", "journal"))  # 4 within 4–6
    [finding] = failures(KeywordsCheck(), make_ctx("springer", "journal", keywords=["a", "b"]))
    assert (finding.expected, finding.actual) == ("4–6 items", "2")
    assert failures(KeywordsCheck(), make_ctx("ieee", keywords=[]))[0].message == "Index Terms are missing."


def test_affiliation_country_required_by_acm(make_ctx):
    assert passes(AuthorsCheck(), make_ctx("acm"))
    [finding] = failures(AuthorsCheck(), make_ctx("acm", affiliations=["Example University"]))
    assert finding.actual == "Example University"


def test_elsevier_highlights(make_ctx, manuscript):
    assert failures(HighlightsCheck(), make_ctx("elsevier"))[0].message == "Highlights are missing."
    good = Section(heading="Highlights", source_heading="Highlights",
                   content="• Edge caching cuts latency\n• Works for video\n• Cheap to deploy")
    assert passes(HighlightsCheck(), make_ctx("elsevier", sections=[good, *manuscript.sections]))
    long = good.model_copy(update={"content": "• " + "x" * 90 + "\n• b\n• c"})
    [finding] = failures(HighlightsCheck(), make_ctx("elsevier", sections=[long, *manuscript.sections]))
    assert finding.actual == "90 characters"


@pytest.mark.parametrize("content", [
    "Edge caching cuts \\emph{latency}.\n\nWorks for video.\n\nCheap to deploy.",  # one paragraph each
    "\\begin{itemize}\n\\item Edge caching cuts latency\n\\item Works for video\n\\item Cheap to deploy\n\\end{itemize}",
])
def test_latex_highlights_are_counted_per_item(make_ctx, manuscript, content):
    highlights = Section(heading="Highlights", source_heading="Highlights", content=content)
    ctx = make_ctx("elsevier", content_format="latex", sections=[highlights, *manuscript.sections])
    assert [f.message for f in HighlightsCheck().run(ctx)] == ["3 highlights."]


def test_acm_ccs_concepts(make_ctx, manuscript):
    assert failures(SubjectClassificationCheck(), make_ctx("acm"))
    ccs = Section(heading="CCS Concepts", source_heading="CCS Concepts", content="Networks → Caching")
    assert passes(SubjectClassificationCheck(), make_ctx("acm", sections=[ccs, *manuscript.sections]))


# ── limits, citations, statements ─────────────────────────────

def test_limits(make_ctx):
    assert passes(PageLimitCheck(), make_ctx("ieee", "conference", pdf=pdf_facts(page_count=6)))
    assert failures(PageLimitCheck(), make_ctx("ieee", "conference", pdf=pdf_facts(page_count=8)))[0].actual == "8 pages"
    assert failures(WordLimitCheck(), make_ctx(overrides={"limits": {"max_words": 50}}))
    figures = r"\documentclass{article}" + r"\begin{figure}x\end{figure}" * 3
    assert failures(FloatLimitCheck(), make_ctx(overrides={"limits": {"max_figures": 2}}, latex=figures))


def test_citation_style(make_ctx, manuscript):
    assert passes(CitationStyleCheck(), make_ctx("ieee"))  # [1] is numeric
    [finding] = failures(CitationStyleCheck(), make_ctx("acm", "journal"))  # acmsmall wants author–year
    assert finding.expected == "author-year"
    uncited = [s.model_copy(update={"content": "No citations here."}) for s in manuscript.sections]
    assert failures(ReferencesCitedCheck(), make_ctx(sections=uncited))


def _cites(manuscript, *texts):
    return [s.model_copy(update={"content": text}) for s, text in zip(manuscript.sections, texts)]


def test_citations_point_to_real_references(make_ctx, manuscript):
    refs = [f"Author {n}, Paper {n}, 2020." for n in range(1, 4)]
    assert passes(CitationsResolveCheck(), make_ctx(references=refs, sections=_cites(manuscript, "As in [1]-[3].")))
    [finding] = failures(CitationsResolveCheck(), make_ctx(
        references=refs, sections=_cites(manuscript, "See [2, 4].", "Also [5–6] and [1].")))
    assert finding.message == "[4], [5], [6] cited, but the list has 3."
    # a year range in brackets is not a citation range
    assert passes(CitationsResolveCheck(), make_ctx(references=refs, sections=_cites(manuscript, "From [1990-2020].")))


def test_every_reference_is_cited(make_ctx, manuscript):
    refs = [f"Author {n}, Paper {n}, 2020." for n in range(1, 5)]
    [finding] = failures(ReferencesCitedCheck(), make_ctx(references=refs, sections=_cites(manuscript, "See [1], [3].")))
    assert (finding.message, finding.actual) == ("[2], [4] are never cited in the text.", "2 of 4 cited")
    keyed = [f"\\bibitem{{k{n}}} Author {n}." for n in range(1, 3)]
    assert passes(ReferencesCitedCheck(), make_ctx(references=keyed, sections=_cites(manuscript, "As \\cite{k2,k1} show.")))


def test_ieee_numbers_references_in_citation_order(make_ctx, manuscript):
    refs = [f"Author {n}, Paper {n}, 2020." for n in range(1, 4)]
    in_order = _cites(manuscript, "First [1], then [2] and [1].", "Last [3].")
    assert passes(CitationOrderCheck(), make_ctx("ieee", references=refs, sections=in_order))
    [finding] = failures(CitationOrderCheck(), make_ctx("ieee", references=refs,
                                                        sections=_cites(manuscript, "First [1], then [3].", "[2].")))
    assert finding.message.startswith("Reference [3] is first cited before [2]")
    # generic and ACM papers may order their references another way (e.g. alphabetically)
    assert not CitationOrderCheck().applies(make_ctx("generic", references=refs))


def test_mandatory_statements(make_ctx, manuscript):
    missing = {f.message for f in failures(MandatoryStatementsCheck(), make_ctx("elsevier"))}
    assert "Missing statement: Data Availability." in missing and len(missing) == 4
    declarations = [Section(heading=h, source_heading=h, content="Not applicable.") for h in
                    ["Declaration of Competing Interest", "CRediT Authorship Contribution Statement",
                     "Data Availability", "Funding"]]
    assert passes(MandatoryStatementsCheck(), make_ctx("elsevier", sections=[*manuscript.sections, *declarations]))


# ── content ───────────────────────────────────────────────────

def test_content_preserved(make_ctx):
    assert passes(ContentPreservedCheck(), make_ctx())


@pytest.mark.parametrize("pdf_text, should_pass", [
    ("", False),  # everything dropped
    ("Edge Caching for Video Streaming Jane Doea John Smitha", False),  # body missing
])
def test_content_missing_is_reported(make_ctx, pdf_text, should_pass):
    ctx = make_ctx(pdf=pdf_facts(pdf_text))
    assert passes(ContentPreservedCheck(), ctx) is should_pass


def test_columns_not_judged_on_too_little_text(make_ctx):
    short = make_ctx("ieee", pdf=pdf_facts(narrow_block_ratio=0.0, measured_blocks=2, body_font_size=10.0))
    assert not ColumnsCheck().applies(short)
