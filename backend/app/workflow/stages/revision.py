"""
revision.py — [5] Revision: targeted edits the user reviews one by one (HITL-4)
==================================================================================
    1st call   read the council's report for the current version (and the
               plagiarism decisions) → the Revision Agent proposes drafted
               edits → one review_diff decision per edit (autopilot never
               accepts an edit: the author's words change only with consent)
    answered   the accepted edits are placed exactly as reviewed → a REVISED
               version (formatting and final validation follow)

Issues no edit can fix (new experiments, data only the author has) are
reported in the summary, not papered over. On a later round (final
validation sent the paper back) the agent works from the council's report
on the candidate version, and plagiarism decisions are not acted on twice.
"""

from __future__ import annotations

from typing import Any, Optional

from app.db.models import DocumentVersion, VersionKind
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.review import ReviewReport, ReviewRepository
from app.revision import ProposedEdit, RevisionAgent, RevisionApplyError, RevisionInput, RevisionProposal, apply_edits
from app.similarity import SimilarityReport
from app.validation import CheckFamily, ValidationLedger, latest_result
from app.versions import VersionStore
from app.workflow.impact import changed_parts
from app.workflow.models import StageStatus
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import WorkflowState

EDIT_PREFIX = "edit:"
ACCEPT, REJECT = "accept", "reject"


def edit_decision(edit: ProposedEdit, stage: str) -> DecisionRequest:
    reason = "\n".join([*edit.issues, *([f"Why: {edit.rationale}"] if edit.rationale else [])])
    return DecisionRequest(
        key=f"{EDIT_PREFIX}{edit.id}", stage=stage, kind="review_diff", prompt=edit.title, reason=reason,
        options=[DecisionOption(id=ACCEPT, label="Accept this edit"),
                 DecisionOption(id=REJECT, label="Keep my text")],
        recommended=ACCEPT, allow_skip=True, autopilot=False,
        context={"edit_id": edit.id, "part": edit.part, "before": edit.before, "after": edit.shown_after(),
                 "reference": edit.reference, "warnings": "\n".join(edit.warnings)},
    )


def needs_you(proposal: RevisionProposal, shown: int = 3) -> str:
    if not proposal.not_addressed:
        return ""
    items = "; ".join(f"{n.id} — {n.reason}" for n in proposal.not_addressed[:shown])
    more = f" (+{len(proposal.not_addressed) - shown} more)" if len(proposal.not_addressed) > shown else ""
    return f"{len(proposal.not_addressed)} issue(s) need you: {items}{more}"


def unchanged(state: WorkflowState, summary: str, status: StageStatus = StageStatus.COMPLETED,
              plan: Optional[dict[str, Any]] = None) -> StageOutcome:
    """The text stays as it is. In a later round (final validation sent it back) formatting is not repeated."""
    plan = {**(plan if plan is not None else state.get("revision") or {}), "applied": []}
    goto = "final_validation" if state.get("revision_rounds", 0) > 0 else None
    return StageOutcome(summary=summary, status=status, update={"revision": plan}, goto=goto)


class RevisionStage(Stage):
    name, title = "revision", "Revision"

    def __init__(self, agent: RevisionAgent, versions: VersionStore, reviews: ReviewRepository,
                 ledger: ValidationLedger) -> None:
        self._agent = agent
        self._versions = versions
        self._reviews = reviews
        self._ledger = ledger

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        if answers:
            return await self._apply(state, answers, ctx)
        version = await self._versions.get(state["current_version_id"])
        report = await self._report(state, version, ctx)
        handled = set((state.get("revision") or {}).get("handled_findings") or [])
        decisions = state.get("finding_decisions") or {}
        findings = [f for f in SimilarityReport.model_validate(state.get("similarity") or {"engine": "", "available": False}).findings
                    if f.id in decisions and f.id not in handled]
        issues = list(report.issues) if report is not None and report.available else []
        if not issues and not any(decisions.get(f.id) in ("rewrite", "cite") for f in findings):
            why = ("the council found no issue" if report is not None and report.available
                   else "the council did not review this version")
            return unchanged(state, f"Nothing to revise — {why}, and no flagged passage is to be rewritten or cited.",
                             StageStatus.SKIPPED)

        ctx.status(f"Revision Agent: working on {len(issues)} council issue(s) for V{version.number}...")
        proposal = await self._agent.propose(RevisionInput(
            manuscript=await self._versions.read_manuscript(version), issues=issues,
            failed=report.failed_criteria if report is not None else [], findings=findings, decisions=decisions,
        ), ctx.status)
        if proposal.unavailable:
            return unchanged(state, f"Not run — {proposal.unavailable}", StageStatus.SKIPPED)
        plan: dict[str, Any] = {
            **(state.get("revision") or {}), "round": state.get("revision_rounds", 0), "from_version_id": version.id,
            "origin_version_id": (state.get("revision") or {}).get("origin_version_id") or version.id,
            "report_id": report.id if report is not None else None, "analysis": proposal.analysis,
            "edits": [e.model_dump(mode="json") for e in proposal.edits],
            "not_addressed": [n.model_dump(mode="json") for n in proposal.not_addressed],
            "applied": [], "version_id": None,
        }
        open_issues = needs_you(proposal)
        if not proposal.edits:
            return unchanged(state, " ".join(x for x in ("No edit to propose.", open_issues) if x), plan=plan)
        fixes = len({a for e in proposal.edits for a in e.addresses})
        summary = f"{len(proposal.edits)} edit(s) for {fixes} finding(s) — review each one."
        return StageOutcome.ask([edit_decision(e, self.name) for e in proposal.edits],
                                summary=" ".join(x for x in (summary, open_issues) if x), update={"revision": plan})

    async def _report(self, state: WorkflowState, version: DocumentVersion, ctx: StageContext) -> Optional[ReviewReport]:
        """The council's report on this version (from the ledger), else the run's latest one."""
        result = latest_result(await self._ledger.list_results(version.id), CheckFamily.REVIEW)
        report_id = (result.details or {}).get("report_id") if result is not None else None
        report_id = report_id or (state.get("review") or {}).get("report_id")
        return await self._reviews.get_review(ctx.session_id, report_id) if report_id else None

    async def _apply(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        plan = dict(state.get("revision") or {})
        edits = [ProposedEdit.model_validate(e) for e in plan.get("edits") or []]
        accepted = [e for e in edits if answers.get(f"{EDIT_PREFIX}{e.id}") == ACCEPT]
        plan["handled_findings"] = sorted({*(plan.get("handled_findings") or []),
                                           *(a for e in edits if e.source == "plagiarism" for a in e.addresses)})
        open_issues = needs_you(RevisionProposal.model_validate({"not_addressed": plan.get("not_addressed") or []}))
        if not accepted:
            return unchanged(state, " ".join(x for x in ("You kept your text — no edit applied.", open_issues) if x),
                             plan=plan)

        version = await self._versions.get(state["current_version_id"])
        manuscript = await self._versions.read_manuscript(version)
        try:
            revised = apply_edits(manuscript, accepted)
        except RevisionApplyError as exc:
            ctx.warning(f"The accepted edits could not be applied: {exc}")
            return unchanged(state, f"No change — the accepted edits could not be applied ({exc}).",
                             StageStatus.FAILED, plan=plan)
        listing = "; ".join(f"{e.id} {e.title}" + (f" ({', '.join(e.addresses)})" if e.addresses else "")
                            for e in accepted)
        new = await self._versions.create(
            ctx.session_id, VersionKind.REVISED, version.journal_id, version.article_type, revised,
            parent_id=version.id, created_by_stage=self.name, changed_sections=changed_parts(manuscript, revised),
            summary=f"Revised by the Revision Agent with your approval: {listing}.",
        )
        plan.update(applied=[e.id for e in accepted], version_id=new.id, revised=True)
        summary = f"V{new.number}: applied {len(accepted)} of {len(edits)} edit(s) ({', '.join(e.id for e in accepted)})."
        return StageOutcome(summary=" ".join(x for x in (summary, open_issues) if x), version_id=new.id,
                            update={"current_version_id": new.id, "revision": plan})
