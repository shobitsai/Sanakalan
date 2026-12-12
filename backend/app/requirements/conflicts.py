"""
conflicts.py — Deterministic conflict detection
==================================================
No LLM here: given rules and the paper, the same input always gives the
same conflicts.

* `check_request` — one requested value against the journal (used by the
  Formatting Agent for chat instructions, and below).
* `rule_conflicts` — rule × rule: the journal profile, its guideline
  documents and the author's own requirements disagree on a setting, or a
  rule sets something the profile leaves open.
* `document_conflicts` — rule × document facts: the paper as written breaks
  a rule (abstract too long, missing keywords or sections, too many
  figures, ...). Uses the formatting validator's own content checks, so the
  stage and final validation can never disagree on what a rule means.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Literal, Optional

from app.documents import Manuscript
from app.formatting import CompileResult
from app.formatting.compilation.models import LatexDiagnostics
from app.journals.models import JournalRequirements
from app.requirements.models import SourcedRule
from app.requirements.settings import SETTINGS, Setting
from app.validation import FormattingValidator, ValidationSubject
from app.validation.models import CheckCategory, CheckResult, CheckScope


def fingerprint(*parts: Any) -> str:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:16]


# ── one requested value ───────────────────────────────────────

@dataclass(frozen=True)
class RequestCheck:
    name: str
    setting: Setting
    outcome: Literal["invalid", "same", "adds", "differs"]
    value: Any = None
    current: Any = None
    error: str = ""


def check_request(name: str, raw: str, requirements: JournalRequirements) -> RequestCheck:
    """A requested value for one setting, compared with what the journal's rules say."""
    setting = SETTINGS[name]
    try:
        value = setting.parse(raw)
    except ValueError as exc:
        return RequestCheck(name, setting, "invalid", error=str(exc))
    current = setting.current(requirements)
    if value == current:
        return RequestCheck(name, setting, "same", value, current)
    if current is None:  # the journal sets nothing here: the request adds a rule
        return RequestCheck(name, setting, "adds", value, current)
    return RequestCheck(name, setting, "differs", value, current)


# ── rule × rule ───────────────────────────────────────────────

@dataclass(frozen=True)
class Candidate:
    """One value for a setting and everyone who asks for it."""

    value: Any
    journal: bool = False
    rules: tuple[SourcedRule, ...] = ()

    def who(self, journal_name: str) -> str:
        names = [journal_name] if self.journal else []
        for rule in self.rules:
            name = "your requirements" if rule.origin == "user" else rule.source
            if name not in names:
                names.append(name)
        return " and ".join(names)


@dataclass(frozen=True)
class RuleConflict:
    setting: str
    kind: Literal["adds", "conflict"]  # adds: a new rule the profile leaves open; conflict: sources disagree
    candidates: tuple[Candidate, ...]  # distinct values; the journal's first (if it sets one)
    default: Any = None  # the profile's default this replaces (when the profile is only a set of defaults)

    @property
    def key(self) -> str:
        return f"rule:{self.setting}"

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.setting, [repr(c.value) for c in self.candidates], self.kind)

    @property
    def recommended(self) -> int:
        """Index of the value to recommend: a guideline's (newer and specific to the journal), else the journal's."""
        for index, candidate in enumerate(self.candidates):
            if any(r.origin == "guideline" for r in candidate.rules):
                return index
        return 0


def rule_conflicts(
    requirements: JournalRequirements, rules: list[SourcedRule], profile_is_binding: bool = True
) -> tuple[list[RuleConflict], list[str]]:
    """Settings where the rules change the journal's value or disagree; notes for rules that only confirm it.

    `profile_is_binding=False` is for a profile that only holds defaults (no venue chosen yet): a rule
    that replaces one of its values fills a gap rather than contradicting the journal.
    """
    conflicts, notes = [], []
    by_setting: dict[str, list[SourcedRule]] = {}
    for rule in rules:
        if rule.setting in SETTINGS:
            by_setting.setdefault(rule.setting, []).append(rule)
    for name, found in by_setting.items():
        setting = SETTINGS[name]
        journal_value = setting.current(requirements)
        values: list[Any] = []
        for rule in found:
            if rule.value not in values:
                values.append(rule.value)
        if values == [journal_value]:
            notes.append(f"The {setting.label} ({setting.describe(journal_value)}) is confirmed by "
                         + Candidate(journal_value, rules=tuple(found)).who(requirements.name) + ".")
            continue
        binding = profile_is_binding and journal_value is not None
        candidates = [Candidate(v, journal=binding and v == journal_value,
                                rules=tuple(r for r in found if r.value == v)) for v in values]
        if binding and journal_value not in values:
            candidates.insert(0, Candidate(journal_value, journal=True))
        candidates.sort(key=lambda c: not c.journal)  # the journal's value first
        kind = "adds" if not binding and len(values) == 1 else "conflict"
        conflicts.append(RuleConflict(name, kind, tuple(candidates),
                                      default=None if profile_is_binding else journal_value))
    return conflicts, notes


# ── rule × document facts ─────────────────────────────────────

_DOCUMENT_CATEGORIES = {CheckCategory.FRONT_MATTER, CheckCategory.STRUCTURE, CheckCategory.LIMITS,
                        CheckCategory.STATEMENTS}


@dataclass(frozen=True)
class DocumentConflict:
    check_id: str
    findings: tuple[CheckResult, ...]
    waiver: Optional[dict[str, Any]] = field(default=None)  # overrides that accept the paper as it is

    @property
    def key(self) -> str:
        return f"document:{self.check_id}"

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.check_id, sorted(f"{f.message}|{f.expected}" for f in self.findings))

    @property
    def message(self) -> str:
        parts = []
        for finding in self.findings:
            text = finding.message.rstrip(".")
            if finding.expected or finding.actual:
                text += f" (rule: {finding.expected or '—'}; paper: {finding.actual or 'missing'})"
            parts.append(text)
        return "; ".join(parts) + "."


Waiver = Callable[[JournalRequirements, tuple[CheckResult, ...]], dict[str, Any]]

_WAIVERS: dict[str, Waiver] = {
    "front_matter.title": lambda req, f: {"front_matter": {"title_max_words": None}},
    "front_matter.abstract": lambda req, f: {"front_matter": {"abstract": {
        "required": False, "min_words": None, "max_words": None, "structured": False}}},
    "front_matter.keywords": lambda req, f: {"front_matter": {"keywords": {
        "required": False, "min_count": None, "max_count": None}}},
    "front_matter.highlights": lambda req, f: {"front_matter": {"highlights": {"required": False}}},
    "front_matter.subject_classification": lambda req, f: {"front_matter": {"subject_classification": {
        "required": False}}},
    "front_matter.authors": lambda req, f: {"front_matter": {
        "require_authors": False, "require_affiliations": False, "require_affiliation_country": False}},
    "structure.required_sections": lambda req, f: {"structure": {"required_sections": [
        name for name in req.structure.required_sections if name not in {x.expected for x in f}]}},
    "structure.section_order": lambda req, f: {"structure": {"enforce_order": False}},
    "limits.words": lambda req, f: {"limits": {"max_words": None}},
    "limits.references": lambda req, f: {"limits": {"max_references": None}},
    "limits.figures_tables": lambda req, f: {"limits": {"max_figures": None, "max_tables": None}},
    "statements.mandatory": lambda req, f: {"mandatory_statements": []},
}


def _body(manuscript: Manuscript) -> str:
    """The paper's body as the content checks read it (figure/table environments included)."""
    return "\n\n".join(s.content for s in manuscript.sections)


def document_conflicts(
    validator: FormattingValidator, manuscript: Manuscript, requirements: JournalRequirements
) -> list[DocumentConflict]:
    """The rules the paper's content breaks today (checks that need a compiled PDF are left to formatting)."""
    not_built = CompileResult(success=False, diagnostics=LatexDiagnostics())
    subject = ValidationSubject(manuscript, requirements, _body(manuscript), not_built)
    report = validator.validate(subject, scopes=[CheckScope.TEXT])
    by_check: dict[str, list[CheckResult]] = {}
    for finding in report.failures:
        if finding.severity == "error" and finding.category in _DOCUMENT_CATEGORIES:
            by_check.setdefault(finding.check_id, []).append(finding)
    conflicts = []
    for check_id, findings in by_check.items():
        waive = _WAIVERS.get(check_id)
        conflicts.append(DocumentConflict(check_id, tuple(findings),
                                          waive(requirements, tuple(findings)) if waive else None))
    return conflicts
