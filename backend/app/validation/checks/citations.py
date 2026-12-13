"""citations.py — In-text citations match the journal's style, point to real references, cite every
reference, and (where the journal numbers references by first citation, e.g. IEEE) come in order."""

from __future__ import annotations

import re

from app.validation.checks.base import FormattingCheck
from app.validation.models import CheckCategory, Finding
from app.validation.subject import ValidationContext

_NUMERIC = re.compile(r"\[\d+(?:\s*[,–-]\s*\d+)*\]|\\cite[pt]?\*?\{")
_AUTHOR_YEAR = re.compile(
    r"\([A-Z][\w'-]+(?: et al\.?| and [A-Z][\w'-]+)?,? (?:19|20)\d{2}[a-z]?\)"
    r"|[A-Z][\w'-]+ et al\. \((?:19|20)\d{2}[a-z]?\)"
)
# one citation: '[3]', '[2, 5]', '[4–6]' or '\cite{a,b}' — in reading order
_CITATION = re.compile(r"\[(?P<numbers>\d+(?:\s*[-–,]\s*\d+)*)\]|\\cite[pt]?\*?(?:\[[^\]]*\])?\{(?P<keys>[^}]*)\}")
_BIBITEM = re.compile(r"^\s*\\bibitem(?:\[[^\]]*\])?\{([^}]*)\}")
_SHOWN = 6  # reference numbers named in one message


def _body(ctx: ValidationContext) -> str:
    return "\n".join(section.content for section in ctx.manuscript.sections)


def _cited(ctx: ValidationContext) -> list[str]:
    """Every citation in reading order (abstract first): numbers as '3', LaTeX keys as written."""
    found: list[str] = []
    for text in [ctx.manuscript.abstract, *(s.content for s in ctx.manuscript.sections)]:
        for match in _CITATION.finditer(text):
            if match.group("numbers"):
                for item in re.split(r"\s*,\s*", match.group("numbers")):
                    bounds = [int(n) for n in re.split(r"\s*[-–]\s*", item)]
                    if bounds[0] < 1000 and bounds[-1] - bounds[0] <= 50:  # '[1990-2020]', '[2019]' are years
                        found += [str(n) for n in range(bounds[0], bounds[-1] + 1)]
            else:
                found += [key.strip() for key in match.group("keys").split(",") if key.strip()]
    return found


def _number_of(ctx: ValidationContext) -> dict[str, int]:
    """Citation → reference number: '3' → 3, and a bibitem key → its entry's position."""
    numbers = {str(i): i for i in range(1, len(ctx.manuscript.references) + 1)}
    for i, entry in enumerate(ctx.manuscript.references, start=1):
        if match := _BIBITEM.match(entry):
            numbers[match.group(1)] = i
    return numbers


def _listed(numbers: list[int]) -> str:
    shown = ", ".join(f"[{n}]" for n in numbers[:_SHOWN])
    return shown + (f" and {len(numbers) - _SHOWN} more" if len(numbers) > _SHOWN else "")


class CitationStyleCheck(FormattingCheck):
    id = "citations.style"
    category = CheckCategory.CITATIONS
    severity = "warning"
    description = "In-text citations follow the journal's style (numeric vs author–year)."

    def run(self, ctx: ValidationContext) -> list[Finding]:
        body = _body(ctx)
        numeric, author_year = len(_NUMERIC.findall(body)), len(_AUTHOR_YEAR.findall(body))
        required = ctx.requirements.citations.style
        if numeric + author_year == 0:
            return [self.ok("No in-text citations to check.")]
        wrong = author_year > numeric if required == "numeric" else numeric > author_year
        if not wrong:
            return [self.ok(f"Citations use the {required} style.")]
        example = "[1]" if required == "numeric" else "(Smith et al., 2020)"
        return [self.fail(f"In-text citations do not use the {required} style.",
                          f"Rewrite citations like {example} ({ctx.requirements.citations.reference_format}).",
                          expected=required, actual=f"{numeric} numeric, {author_year} author–year")]


class CitationsResolveCheck(FormattingCheck):
    id = "citations.resolve"
    category = CheckCategory.CITATIONS
    description = "Every numbered citation points to an entry in the reference list."

    def run(self, ctx: ValidationContext) -> list[Finding]:
        # \cite{key} papers are checked when LaTeX compiles them (build.unresolved_references)
        numbered = sorted({int(c) for c in _cited(ctx) if c.isdigit()})
        count = len(ctx.manuscript.references)
        missing = [n for n in numbered if not 1 <= n <= count]
        if not missing:
            return [self.ok("Every numbered citation has a reference." if numbered else "No numbered citations.")]
        has = f"the list has {count}" if count else "there is no reference list"
        return [self.fail(f"{_listed(missing)} cited, but {has}.",
                          "Add the missing entries to the reference list, or correct the citation numbers.",
                          expected=f"citations [1]–[{count}]" if count else "a reference list",
                          actual=_listed(missing))]


class ReferencesCitedCheck(FormattingCheck):
    id = "citations.references_cited"
    category = CheckCategory.CITATIONS
    severity = "warning"
    description = "Every reference in the list is cited in the text."

    def applies(self, ctx: ValidationContext) -> bool:
        return bool(ctx.manuscript.references)

    def run(self, ctx: ValidationContext) -> list[Finding]:
        number_of = _number_of(ctx)
        cited = {number_of[c] for c in _cited(ctx) if c in number_of}
        total = len(ctx.manuscript.references)
        if not cited:
            return [self.fail("None of the references are cited in the text.",
                              "Cite each reference where it is used, e.g. [1].",
                              actual=f"{total} references, 0 citations")]
        uncited = [n for n in range(1, total + 1) if n not in cited]
        if not uncited:
            return [self.ok(f"All {total} references are cited in the text.")]
        return [self.fail(f"{_listed(uncited)} {'is' if len(uncited) == 1 else 'are'} never cited in the text.",
                          "Cite each reference where it is used, or remove the ones the paper does not use.",
                          expected=f"all {total} cited", actual=f"{total - len(uncited)} of {total} cited")]


class CitationOrderCheck(FormattingCheck):
    id = "citations.order"
    category = CheckCategory.CITATIONS
    severity = "warning"
    description = "References are numbered in the order they are first cited (IEEE, Elsevier numbered)."

    def applies(self, ctx: ValidationContext) -> bool:
        rules = ctx.requirements.citations
        return rules.style == "numeric" and rules.order == "appearance" and bool(ctx.manuscript.references)

    def run(self, ctx: ValidationContext) -> list[Finding]:
        number_of = _number_of(ctx)
        first: list[int] = []
        for citation in _cited(ctx):
            n = number_of.get(citation)
            if n is not None and n not in first:
                first.append(n)
        for position, n in enumerate(first):
            earlier = max(first[:position], default=0)
            if n < earlier:
                return [self.fail(
                    f"Reference [{earlier}] is first cited before [{n}]: the list is not numbered in citation order.",
                    f"{ctx.requirements.citations.reference_format} numbers references in the order they are first "
                    "cited — renumber the list and the [n] markers to match.",
                    expected="[1], [2], [3], … in order of first citation",
                    actual="first cited: " + ", ".join(f"[{x}]" for x in first[:max(position + 1, 4)]) + " …")]
        return [self.ok("References are numbered in the order they are first cited.")]
