"""
approval.py — [9] Mandatory final approval (HITL-7), never automatic
=======================================================================
On approval the candidate becomes an immutable FINAL version (same content
and files), recorded in its ledger; export = downloading that version
(PDF, .tex, DOCX). Not approving ends the run without a final version.
"""

from __future__ import annotations

from app.db.models import VersionKind
from app.decisions import DecisionAnswers, DecisionOption, DecisionRequest
from app.validation import CheckFamily, LedgerStatus, ValidationLedger, ValidationResult
from app.versions import VersionStore
from app.workflow.stages.base import Stage, StageContext, StageOutcome
from app.workflow.state import STOP, WorkflowState

KEY = "approval.final"
APPROVE, NOT_YET = "approve", "not_yet"


class ApprovalStage(Stage):
    name, title = "approval", "Final approval"

    def __init__(self, versions: VersionStore, ledger: ValidationLedger) -> None:
        self._versions = versions
        self._ledger = ledger

    async def run(self, state: WorkflowState, answers: DecisionAnswers, ctx: StageContext) -> StageOutcome:
        candidate = await self._versions.get(state["current_version_id"])
        with_issues = bool(state.get("accepted_with_issues"))
        if not answers:
            check = state.get("final_check") or {}
            families = check.get("families", {})
            reason = "; ".join(f"{name}: {f['summary']}" for name, f in families.items())
            return StageOutcome.ask([DecisionRequest(
                key=KEY, stage=self.name, kind="approve",
                prompt=f"Approve V{candidate.number} as the final version"
                       + (" with its open issues?" if with_issues else "?"),
                reason=reason,
                options=[DecisionOption(id=APPROVE, label="Approve as final"),
                         DecisionOption(id=NOT_YET, label="Not yet")],
                recommended=None if with_issues else APPROVE, allow_skip=False, autopilot=False,
                context={"version_id": candidate.id},  # the app shows this version's plagiarism and council reports
            )], summary=f"Waiting for your approval of V{candidate.number}.")

        if answers.get(KEY) != APPROVE:
            return StageOutcome(summary=f"V{candidate.number} was not approved.", goto=STOP,
                                update={"outcome": f"Not approved — V{candidate.number} stays a draft."})

        final = await self._versions.copy(
            candidate, VersionKind.FINAL, created_by_stage=self.name,
            summary=f"Final version — V{candidate.number} approved" + (" with open issues." if with_issues else "."),
        )
        await self._ledger.add_result(ValidationResult(
            session_id=ctx.session_id, version_id=final.id, check_family=CheckFamily.APPROVAL,
            status=LedgerStatus.PASSED, summary="Approved by the author.",
            details={"approved_version_id": candidate.id, "accepted_with_issues": with_issues},
        ))
        return StageOutcome(
            summary=f"Approved — V{final.number} is the final version.", version_id=final.id,
            update={"current_version_id": final.id, "final_version_id": final.id,
                    "outcome": f"V{final.number} is final — download it as PDF, LaTeX or Word."},
        )
