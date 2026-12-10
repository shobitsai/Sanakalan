"""
requirements.py — [2] The rules the paper must meet (placeholder until Phase 3)
==================================================================================
Today: the session's journal profile, plus a first look at document facts
against it (information only — the Formatting Agent asks about them later).
Phase 3 adds parsing of extra guidelines (text / URL / PDF), the
deterministic conflict detector and HITL-1 (resolve conflicts).
"""

from __future__ import annotations

from app.decisions import DecisionAnswers
from app.documents import Manuscript
from app.journals import JournalCatalog, JournalRequirements
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState


def document_facts(manuscript: Manuscript, req: JournalRequirements) -> list[str]:
    """Rules the paper visibly does not meet yet (what Phase 3's conflict detector will turn into decisions)."""
    facts = []
    abstract_words, limit = len(manuscript.abstract.split()), req.front_matter.abstract.max_words
    if limit and abstract_words > limit:
        facts.append(f"the abstract has {abstract_words} words (limit {limit})")
    if req.front_matter.keywords.required and not manuscript.keywords:
        facts.append(f"no {req.front_matter.keywords.label.lower()} yet")
    return facts


class RequirementsStage(Stage):
    name, title = "requirements", "Requirements"
    implemented, phase = False, 3

    def __init__(self, journals: JournalCatalog, versions: VersionStore) -> None:
        self._journals = journals
        self._versions = versions

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        req = self._journals.resolve(state["journal_id"], state["article_type"])
        manuscript = await self._versions.read_manuscript(await self._versions.get(state["current_version_id"]))
        facts = document_facts(manuscript, req)
        summary = f"{req.name} — {req.article_type_label} (profile {req.profile_version})."
        if facts:
            summary += " To resolve during formatting: " + "; ".join(facts) + "."
        return StageOutcome(summary=summary + " Guideline parsing and conflict detection arrive in Phase 3.")
