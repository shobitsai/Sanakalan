"""Deterministic conflict detection: rule × rule and rule × document facts."""

from app.documents.models import Manuscript, Section
from app.requirements.conflicts import check_request, document_conflicts, rule_conflicts
from app.requirements.models import SourcedRule
from app.validation import FormattingValidator, default_checks
from tests.conftest import TEXT_ONLY_VALIDATION


def _rule(setting, value, origin="guideline", source="guide.pdf"):
    return SourcedRule(setting=setting, value=value, quote=f"The {setting} is {value}.", origin=origin, source=source)


def test_a_requested_value_against_the_journal(catalog):
    req = catalog.resolve("generic")  # 12 pt, no page limit
    assert check_request("font_size_pt", "12", req).outcome == "same"
    assert check_request("font_size_pt", "11", req).outcome == "differs"
    assert check_request("max_pages", "10", req).outcome == "adds"
    invalid = check_request("columns", "4", req)
    assert invalid.outcome == "invalid" and "not one of" in invalid.error


def test_rules_that_agree_with_the_journal_only_confirm_it(catalog):
    conflicts, notes = rule_conflicts(catalog.resolve("generic"), [_rule("font_size_pt", 12)])
    assert conflicts == [] and "confirmed by guide.pdf" in notes[0]


def test_a_rule_for_something_the_journal_leaves_open_is_an_addition(catalog):
    [conflict], _ = rule_conflicts(catalog.resolve("generic"), [_rule("max_pages", 10)])
    assert (conflict.kind, conflict.key, [c.value for c in conflict.candidates]) == ("adds", "rule:max_pages", [10])


def test_disagreeing_sources_are_a_conflict_with_the_journal_first(catalog):
    req = catalog.resolve("generic")
    [conflict], _ = rule_conflicts(req, [_rule("font_size_pt", 11), _rule("font_size_pt", 10, "user", "you")])
    assert conflict.kind == "conflict"
    assert [(c.value, c.who(req.name)) for c in conflict.candidates] == [
        (12, "Generic Academic Paper"), (11, "guide.pdf"), (10, "your requirements")]
    assert conflict.recommended == 1  # the journal's own guidelines beat the generic profile


def test_a_profile_of_defaults_lets_guidelines_replace_its_values(catalog):
    req = catalog.resolve("generic")  # no venue chosen: 12 pt is only a default
    [conflict], _ = rule_conflicts(req, [_rule("font_size_pt", 11)], profile_is_binding=False)
    assert (conflict.kind, conflict.default, [c.value for c in conflict.candidates]) == ("adds", 12, [11])
    # sources that disagree with each other are still a conflict (between them only)
    [both], _ = rule_conflicts(req, [_rule("font_size_pt", 11), _rule("font_size_pt", 10, "user")], False)
    assert both.kind == "conflict" and [c.value for c in both.candidates] == [11, 10]


def test_the_journal_is_recommended_over_the_authors_wish(catalog):
    [conflict], _ = rule_conflicts(catalog.resolve("generic"), [_rule("font_size_pt", 10, "user")])
    assert conflict.recommended == 0


def test_the_conflict_fingerprint_changes_with_its_values(catalog):
    req = catalog.resolve("generic")
    [a], _ = rule_conflicts(req, [_rule("font_size_pt", 11)])
    [b], _ = rule_conflicts(req, [_rule("font_size_pt", 11, source="other.pdf")])
    [c], _ = rule_conflicts(req, [_rule("font_size_pt", 10)])
    assert a.fingerprint == b.fingerprint != c.fingerprint


def _paper(abstract_words: int, headings=("Introduction", "Methodology", "Results", "Conclusion")) -> Manuscript:
    return Manuscript(content_format="plain", title="Edge caching", authors=["A"], affiliations=["U, India"],
                      abstract="word " * abstract_words, keywords=["a", "b"],
                      sections=[Section(heading=h, source_heading=h, content="Text.") for h in headings],
                      references=["[1] A. B, X, 2020."])


def test_the_paper_is_checked_with_the_validators_own_rules(catalog):
    validator = FormattingValidator(default_checks(), TEXT_ONLY_VALIDATION)
    req = catalog.resolve("generic", overrides={"front_matter": {"abstract": {"max_words": 150}}})
    assert document_conflicts(validator, _paper(100), req) == []

    found = {c.check_id: c for c in document_conflicts(validator, _paper(200, ("Introduction", "Results")), req)}
    assert set(found) == {"front_matter.abstract", "structure.required_sections"}
    assert "200" in found["front_matter.abstract"].message
    assert found["structure.required_sections"].waiver == {
        "structure": {"required_sections": ["Introduction", "Results", "References"]}}

    # waiving both makes the same paper pass
    waived = catalog.resolve("generic", overrides={**found["front_matter.abstract"].waiver,
                                                   **found["structure.required_sections"].waiver})
    assert document_conflicts(validator, _paper(200, ("Introduction", "Results")), waived) == []


def test_figure_limits_count_the_papers_figures(catalog):
    validator = FormattingValidator(default_checks(), TEXT_ONLY_VALIDATION)
    paper = _paper(100)
    paper.sections[1].content = "\\begin{figure}x\\end{figure}\n\n\\begin{figure*}y\\end{figure*}"
    req = catalog.resolve("generic", overrides={"limits": {"max_figures": 1}})
    [conflict] = document_conflicts(validator, paper, req)
    assert conflict.check_id == "limits.figures_tables" and conflict.key == "document:limits.figures_tables"
