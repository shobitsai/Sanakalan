"""
rubric.py — What the LLM Council judges, and how a score is anchored
=======================================================================
The 11 review criteria of the architecture (Doc 2 §7). Each council
criterion has five anchored descriptions, so "3" means the same to every
reviewer and on every run (lower variance, comparable rounds).

Formatting compliance is NOT scored by the models: the deterministic
formatting checks (validator + journal profile) own it, and the report shows
their result for that criterion instead.

Bump RUBRIC_VERSION whenever a criterion or an anchor changes — it is stored
on every report, and a report is only reused for the same rubric.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

RUBRIC_VERSION = "2026-12-12.1"

CouncilCriterion = Literal[
    "requirements", "methodology", "results", "language", "literature", "structure",
    "technical", "novelty", "suitability", "reproducibility",
]
FORMATTING = "formatting"  # judged by the formatting checks, not the council


@dataclass(frozen=True)
class Criterion:
    id: str
    name: str
    question: str
    anchors: tuple[str, str, str, str, str]  # what a 1, 2, 3, 4 and 5 look like


CRITERIA: dict[str, Criterion] = {c.id: c for c in (
    Criterion("requirements", "Requirements fulfilment",
              "Does the paper meet the journal's and the author's stated requirements for its content "
              "(article type, required sections and statements, length and abstract limits)?",
              ("Ignores most stated requirements.",
               "Misses several requirements, some of them essential.",
               "Meets the essential requirements; a few others are missed.",
               "Meets nearly all requirements; only minor gaps.",
               "Meets every stated requirement.")),
    Criterion("methodology", "Methodological rigour",
              "Is the method appropriate for the question, clearly described and justified, with sound design "
              "(baselines, controls, data, statistics)?",
              ("No identifiable or a clearly unsuitable method.",
               "Method is vague or has serious design flaws.",
               "Method is suitable but under-specified or partly unjustified.",
               "Sound, well-described method with minor gaps.",
               "Rigorous, fully justified method; design choices anticipate obvious objections.")),
    Criterion("results", "Results and discussion",
              "Are the results presented clearly, do they support the claims, and does the discussion interpret "
              "them honestly, including limitations?",
              ("No results, or results that contradict the claims.",
               "Results are thin or do not support the main claims.",
               "Results support the main claims; discussion is shallow or limitations are missing.",
               "Clear, convincing results with a thoughtful discussion.",
               "Compelling results; discussion is insightful and candid about limitations.")),
    Criterion("language", "Language and grammar",
              "Is the English correct, precise and readable for an academic audience?",
              ("Frequent errors make the paper hard to understand.",
               "Many errors or awkward phrasing distract the reader.",
               "Understandable, with noticeable errors or imprecise wording.",
               "Clear and correct, with only occasional slips.",
               "Polished, precise academic prose throughout.")),
    Criterion("literature", "Literature and citations",
              "Does the paper situate itself in the relevant literature, cite sources for its claims, and "
              "compare with closely related work?",
              ("No meaningful engagement with prior work.",
               "Sparse or outdated citations; key related work missing.",
               "Adequate coverage, but some claims are uncited or key comparisons missing.",
               "Good coverage; claims are supported by appropriate citations.",
               "Comprehensive, current and critical engagement with the literature.")),
    Criterion("structure", "Structure and organisation",
              "Is the paper logically organised, with sections that do their job and an argument that flows?",
              ("No discernible structure.",
               "Disorganised; content is in the wrong places or repeated.",
               "Conventional structure with some misplaced or unbalanced parts.",
               "Well organised; the argument is easy to follow.",
               "Exemplary organisation; every section advances the argument.")),
    Criterion("technical", "Technical correctness",
              "Are the claims, equations, algorithms, numbers and terminology correct and internally consistent?",
              ("Fundamental technical errors.",
               "Significant errors or inconsistencies that affect the conclusions.",
               "Mostly correct; some errors or unclear details that do not change the conclusions.",
               "Correct, with only trivial slips.",
               "Fully correct and precise; nothing to fix.")),
    Criterion("novelty", "Novelty and contribution",
              "Does the paper make a clear, original contribution beyond existing work, and state it explicitly?",
              ("No contribution beyond existing work.",
               "Incremental; the contribution is unclear or overstated.",
               "A modest but genuine contribution, stated somewhat vaguely.",
               "A clear, original contribution that is well positioned.",
               "A significant, clearly articulated advance.")),
    Criterion("suitability", "Journal suitability",
              "Do the topic, scope, depth and style fit the chosen journal and article type?",
              ("Clearly outside the journal's scope or the article type.",
               "Weak fit; would need major reshaping for this venue.",
               "Acceptable fit, with some mismatch in scope, depth or style.",
               "Good fit for the journal and article type.",
               "An excellent fit; typical of the journal's best papers.")),
    Criterion("reproducibility", "Reproducibility",
              "Could a competent researcher reproduce the work from what is given (data, code, parameters, "
              "settings, materials)?",
              ("Impossible to reproduce from the paper.",
               "Key details (data, parameters, procedures) are missing.",
               "Reproducible with effort; several details must be guessed.",
               "Reproducible; only minor details are missing.",
               "Fully reproducible; data, code and settings are available or completely specified.")),
)}

FORMATTING_NAME = "Formatting compliance"
GENERAL = "general"  # an issue whose criterion the model named in a way that matches none
ORDER = [FORMATTING, *CRITERIA]  # the report lists criteria in this order


def name_of(criterion: str) -> str:
    return FORMATTING_NAME if criterion == FORMATTING else CRITERIA[criterion].name


def criterion_id(value: str) -> str:
    """The criterion a model meant: an id, a name ('Methodological rigour') or a word of it ('rigour')."""
    wanted = " ".join(value.casefold().replace("_", " ").replace("-", " ").split())
    if wanted in CRITERIA or wanted == FORMATTING:
        return wanted
    for c in CRITERIA.values():
        if wanted in (c.name.casefold(), c.id) or c.id in wanted or wanted in c.name.casefold():
            return c.id
    return FORMATTING if "format" in wanted else GENERAL


def criteria_text() -> str:
    """The criteria without their anchors (for the cross-review, which already scored with them)."""
    return "\n".join(f"- {c.id} — {c.name}: {c.question}" for c in CRITERIA.values())


def rubric_text() -> str:
    """The rubric as reviewers read it."""
    lines = []
    for c in CRITERIA.values():
        lines.append(f"### {c.id} — {c.name}\n{c.question}")
        lines.extend(f"  {score}: {anchor}" for score, anchor in enumerate(c.anchors, start=1))
    return "\n".join(lines)
