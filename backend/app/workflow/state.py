"""
state.py — The workflow graph's state (kept in the LangGraph checkpoint)
===========================================================================
Plain JSON-compatible values only, so any checkpointer (memory, PostgreSQL)
can persist a paused run and resume it after a restart; typed accessors
convert them back.
"""

from __future__ import annotations

from typing import Any, Optional, TypedDict

from app.workflow.models import WorkflowOptions

STOP = "__stop__"  # `goto` value: end the run here (the user stopped it)


class WorkflowState(TypedDict, total=False):
    # ── input ─────────────────────────────────────────────────
    run_id: str
    session_id: str
    journal_id: str
    article_type: str
    options: dict[str, Any]  # WorkflowOptions
    base_version_id: str  # the version the run started from
    # ── the paper as it stands ────────────────────────────────
    current_version_id: str  # newest version this run produced (or the base)
    final_version_id: Optional[str]
    # ── stage results ─────────────────────────────────────────
    requirements: dict[str, Any]  # the approved set: {"set_id", "number", "overrides"}
    requirements_draft: dict[str, Any]  # while the Requirements stage waits for conflict decisions
    plan: dict[str, Any]
    similarity: dict[str, Any]  # baseline SimilarityReport
    review: dict[str, Any]  # the council's last review: report id, overall, failed criteria (CouncilOutcome.state)
    finding_decisions: dict[str, Optional[str]]  # finding id → rewrite / cite / retain (for the Revision Agent)
    revision: dict[str, Any]  # the Revision Agent's last round: proposed edits, what was applied, the version made
    humanisation: dict[str, Any]  # the readability pass: checked rewrites by part, what was applied
    formatting: dict[str, Any]  # {"thread", "waiting"} while the Formatting Agent waits for answers
    final_check: dict[str, Any]  # last final-validation verdict
    revision_rounds: int
    accepted_with_issues: bool
    outcome: str  # one-line result when the run ends
    # ── control ───────────────────────────────────────────────
    asking: list[dict[str, Any]]  # DecisionRequests the run is about to wait for
    return_to: Optional[str]  # stage that asked the user (run again with the answers)
    answers: dict[str, Optional[str]]  # its answers: decision key → option id / text
    preanswered: dict[str, Optional[str]]  # answers autopilot gave while the rest waits for the user
    goto: Optional[str]  # routing override: a stage name or STOP


def approved_overrides(state: WorkflowState) -> dict[str, Any]:
    """The rule overrides the user approved in the Requirements stage (layered on the journal profile)."""
    return dict((state.get("requirements") or {}).get("overrides") or {})


def options_of(state: WorkflowState) -> WorkflowOptions:
    return WorkflowOptions.model_validate(state.get("options") or {})
