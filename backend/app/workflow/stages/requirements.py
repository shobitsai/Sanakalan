"""
requirements.py — [2] The rules the paper must meet (HITL-1)
===============================================================
    journal profile + guideline documents + the author's requirements
      → rule × rule conflicts           → decisions (round 1)
      → rule × document-fact conflicts  → decisions (round 2, on the rules chosen in round 1)
      → an approved, versioned RequirementSet (stored in the database)

Detection is deterministic (app/requirements/conflicts.py); the LLM only
read the guidelines, and every rule it found carries its source sentence.

Real conflicts are never answered by autopilot. A rule that only fills a
gap in the profile (the journal sets no page limit, the guidelines say 10)
is a plain confirmation that autopilot may accept. A conflict settled in an
earlier run is settled the same way again while it is unchanged.

The approved overrides are what the Formatting Agent and final validation
resolve the journal's rules with.
"""

from __future__ import annotations

from typing import Any, Optional

from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.journals import JournalCatalog, JournalRequirements
from app.journals.merge import deep_merge
from app.requirements.conflicts import DocumentConflict, RuleConflict, document_conflicts, rule_conflicts
from app.requirements.models import RequirementSet, Resolution, SourcedRule
from app.requirements.parser import GuidelineParser, ground
from app.requirements.ports import RequirementsRepository
from app.requirements.settings import SETTINGS
from app.validation import FormattingValidator
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState, options_of

RULES, DOCUMENT = "rules", "document"
APPLY, IGNORE, FIX, WAIVE = "apply", "ignore", "fix", "waive"


def _quote(text: str, limit: int = 220) -> str:
    text = " ".join(text.split())
    return f"“{text if len(text) <= limit else text[: limit - 1] + '…'}”"


# ── the decisions this stage asks ─────────────────────────────

class Ask:
    """One decision plus what each of its options means (kept in the run state until answered)."""

    def __init__(self, request: DecisionRequest, effects: dict[str, dict[str, Any]], fingerprint: str) -> None:
        self.request = request
        self.effects = effects  # option id → {"override": {...}, "summary": "..."}
        self.fingerprint = fingerprint

    def as_state(self) -> dict[str, Any]:
        return {"effects": self.effects, "fingerprint": self.fingerprint, "prompt": self.request.prompt}


def rule_ask(conflict: RuleConflict, req: JournalRequirements, stage: str) -> Ask:
    setting = SETTINGS[conflict.setting]
    if conflict.kind == "adds":
        candidate = conflict.candidates[0]
        rule = candidate.rules[0]
        value = setting.describe(candidate.value)
        return Ask(DecisionRequest(
            key=conflict.key, stage=stage, kind="choice",
            prompt=f"Apply this rule: {setting.label} = {value}?",
            reason=f"{candidate.who(req.name)}: {_quote(rule.quote)} " + (
                f"It replaces the default of {req.name} ({setting.describe(conflict.default)})."
                if conflict.default is not None else f"The journal profile sets no {setting.label}."),
            options=[DecisionOption(id=APPLY, label=f"Apply it ({value})"),
                     DecisionOption(id=IGNORE, label="Ignore it")],
            recommended=APPLY, allow_skip=False, autopilot=True,  # fills a gap — nothing to choose between
            context={"setting": conflict.setting},
        ), {
            APPLY: {"override": setting.override(candidate.value), "summary": f"{setting.label}: {value}"},
            IGNORE: {"override": {}, "summary": f"{setting.label}: not applied"},
        }, conflict.fingerprint)

    options, effects = [], {}
    for index, candidate in enumerate(conflict.candidates):
        option_id, value = f"value{index}", setting.describe(candidate.value)
        quote = candidate.rules[0].quote if candidate.rules else ""
        options.append(DecisionOption(id=option_id, label=f"{value} — {candidate.who(req.name)}",
                                      description=_quote(quote) if quote else "The journal profile's rule."))
        effects[option_id] = {"override": {} if candidate.journal else setting.override(candidate.value),
                              "summary": f"{setting.label}: {value} ({candidate.who(req.name)})"}
    return Ask(DecisionRequest(
        key=conflict.key, stage=stage, kind="choice",
        prompt=setting.ask(),
        reason="The sources disagree: " + "; ".join(
            f"{c.who(req.name)} — {setting.describe(c.value)}" for c in conflict.candidates) + ".",
        options=options, recommended=f"value{conflict.recommended}", allow_skip=False, autopilot=False,
        context={"setting": conflict.setting},
    ), effects, conflict.fingerprint)


def document_ask(conflict: DocumentConflict, stage: str) -> Optional[Ask]:
    if conflict.waiver is None:  # nothing to choose: formatting deals with it
        return None
    hint = conflict.findings[0].fix_hint or ""
    return Ask(DecisionRequest(
        key=conflict.key, stage=stage, kind="choice",
        prompt=f"Your paper does not meet a rule yet: {conflict.message}",
        reason=f"Found in the paper as it is now. {hint}".strip(),
        options=[DecisionOption(id=FIX, label="Keep the rule and fix it in this run",
                                description="Formatting fixes it, or asks you for what is missing."),
                 DecisionOption(id=WAIVE, label="Keep the paper as it is",
                                description="Relax this rule for this paper only; the journal may still ask for it.")],
        recommended=FIX, allow_skip=False, autopilot=False,
        context={"check": conflict.check_id},
    ), {
        FIX: {"override": {}, "summary": f"{conflict.check_id}: fix in this run"},
        WAIVE: {"override": conflict.waiver, "summary": f"{conflict.check_id}: waived for this paper"},
    }, conflict.fingerprint)


# ── the stage ─────────────────────────────────────────────────

class RequirementsStage(Stage):
    name, title = "requirements", "Requirements"

    def __init__(
        self,
        journals: JournalCatalog,
        versions: VersionStore,
        validator: FormattingValidator,
        parser: GuidelineParser,
        repository: RequirementsRepository,
    ) -> None:
        self._journals = journals
        self._versions = versions
        self._validator = validator
        self._parser = parser
        self._repository = repository

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        draft = dict(state.get("requirements_draft") or {})
        if not draft:
            draft = await self._collect(state, ctx)
        elif answers:
            _take_answers(draft, answers)
        journal = self._journals.resolve(state["journal_id"], state["article_type"])

        if draft["phase"] is None:  # round 1: do the sources agree on the rules?
            draft["phase"] = RULES
            rules = [SourcedRule.model_validate(r) for r in draft["rules"]]
            # the default profile (no venue chosen) only holds defaults: guidelines may replace them freely
            binding = state["journal_id"] != self._journals.default_profile_id
            conflicts, notes = rule_conflicts(journal, rules, profile_is_binding=binding)
            for note in notes:
                ctx.status(note)
            asks = _settle(draft, [rule_ask(c, journal, self.name) for c in conflicts], ctx)
            if asks:
                return self._ask(asks, draft, "the rules")

        if draft["phase"] == RULES:  # round 2: does the paper meet the rules chosen?
            draft["phase"] = DOCUMENT
            ctx.status("Checking the paper against the rules...")
            rules_now = self._journals.resolve(state["journal_id"], state["article_type"], draft["overrides"] or None)
            manuscript = await self._versions.read_manuscript(await self._versions.get(state["current_version_id"]))
            found = [document_ask(c, self.name) for c in document_conflicts(self._validator, manuscript, rules_now)]
            asks = _settle(draft, [a for a in found if a is not None], ctx)
            if asks:
                return self._ask(asks, draft, "your paper")

        return await self._approve(state, draft, journal, ctx)

    def _ask(self, asks: list[Ask], draft: dict[str, Any], about: str) -> StageOutcome:
        return StageOutcome.ask([a.request for a in asks],
                                summary=f"{len(asks)} conflict(s) about {about} need your decision.",
                                update={"requirements_draft": draft})

    async def _collect(self, state: WorkflowState, ctx: StageContext) -> dict[str, Any]:
        """Rules from the paper's guideline documents and the author's own requirements."""
        guidelines = await self._repository.list_guidelines(state["session_id"])
        rules: list[SourcedRule] = [r for g in guidelines for r in g.rules]
        if guidelines:
            ctx.status(f"Using {len(rules)} rule(s) from {len(guidelines)} guideline document(s).")
        instructions = options_of(state).instructions.strip()
        if instructions:
            ctx.status("Reading your requirements...")
            try:
                own, _ = ground(await self._parser.extract(instructions), instructions, "user", "your requirements")
            except Exception:  # an unreachable LLM must not stop the run: the journal's rules still apply
                own = []
                ctx.warning("Your requirements could not be read right now — continuing with the journal's rules.")
            if not own:
                ctx.warning("No rule I can apply was found in your requirements "
                            "(ask for changes to the content in the chat).")
            rules += own
        previous = await self._repository.latest_requirement_set(state["session_id"])
        same_journal = previous is not None and (previous.journal_id, previous.article_type) == (
            state["journal_id"], state["article_type"])
        return {
            "phase": None,
            "rules": [r.model_dump(mode="json") for r in rules],
            "sources": [g.id for g in guidelines],
            "source_labels": [g.label for g in guidelines],
            "previous": [r.model_dump() for r in previous.resolutions] if same_journal else [],
            "overrides": {},
            "resolutions": [],
            "asked": {},
        }

    async def _approve(self, state: WorkflowState, draft: dict[str, Any], journal: JournalRequirements,
                       ctx: StageContext) -> StageOutcome:
        """Store the agreed requirements as the paper's next version (or reuse the latest if nothing changed)."""
        proposal = RequirementSet(
            session_id=state["session_id"], run_id=state.get("run_id"),
            journal_id=state["journal_id"], article_type=state["article_type"],
            overrides=draft["overrides"], rules=draft["rules"],
            resolutions=draft["resolutions"], sources=draft["sources"],
        )
        latest = await self._repository.latest_requirement_set(state["session_id"])
        details = [f"{journal.name} — {journal.article_type_label}"]
        if proposal.rules:
            details.append(f"{len(proposal.rules)} rule(s) from "
                           + ", ".join(dict.fromkeys(r.source for r in proposal.rules)))
        if proposal.resolutions:
            details.append("; ".join(r.summary for r in proposal.resolutions))
        if latest is not None and latest.same_rules(proposal):
            approved, note = latest, f" (unchanged since v{latest.number})"
        else:
            proposal.number = (latest.number if latest else 0) + 1
            proposal.summary = ". ".join(details) + "."
            approved, note = await self._repository.add_requirement_set(proposal), ""
        return StageOutcome(
            summary=f"Requirements v{approved.number}{note}: " + ". ".join(details) + ".",
            update={"requirements": {"set_id": approved.id, "number": approved.number,
                                     "overrides": approved.overrides},
                    "requirements_draft": {}},
        )


def _settle(draft: dict[str, Any], asks: list[Ask], ctx: StageContext) -> list[Ask]:
    """Apply the user's earlier choice to conflicts that are unchanged since; return the ones to ask."""
    previous = {r["key"]: r for r in draft["previous"]}
    pending = []
    for ask in asks:
        earlier = previous.get(ask.request.key)
        if earlier and earlier["fingerprint"] == ask.fingerprint and earlier["choice"] in ask.effects:
            _resolve(draft, ask.request.key, ask.as_state(), earlier["choice"])
            ctx.status(f"As you decided before — {ask.effects[earlier['choice']]['summary']}.")
            continue
        draft["asked"][ask.request.key] = ask.as_state()
        pending.append(ask)
    return pending


def _take_answers(draft: dict[str, Any], answers: DecisionAnswers) -> None:
    for key, asked in draft["asked"].items():
        choice = answers.get(key)
        if choice not in asked["effects"]:  # not answered (only possible if skipping were allowed): no change
            choice = next(iter(o for o, e in asked["effects"].items() if not e["override"]), None)
        if choice is not None:
            _resolve(draft, key, asked, choice)
    draft["asked"] = {}


def _resolve(draft: dict[str, Any], key: str, asked: dict[str, Any], choice: str) -> None:
    effect = asked["effects"][choice]
    draft["overrides"] = deep_merge(draft["overrides"], effect["override"])
    draft["resolutions"].append(Resolution(key=key, choice=choice, summary=effect["summary"],
                                           fingerprint=asked["fingerprint"]).model_dump())
