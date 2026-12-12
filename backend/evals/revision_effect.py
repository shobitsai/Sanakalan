"""
revision_effect.py — Does the Revision Agent fix what it targets, without new problems? (Phase 5 eval)
=========================================================================================================
Reviews a paper with the configured council, lets the Revision Agent propose
edits for the council's issues, accepts ALL of them, reviews the revised
paper again and compares:

* targeted issues fixed: a targeted issue counts as fixed when the second
  review raises no issue of the same criterion in the same section
* new issues introduced: issues of the second review in a section the
  revision changed, whose criterion had no issue there before (should be ~0)
* council score before → after, per criterion

    cd backend
    uv run python -m evals.revision_effect                  # the built-in sample paper
    uv run python -m evals.revision_effect paper.pdf --journal ieee --out revision.json

Real models, real cost (two council reviews plus the revision). The issue
matching is by criterion and section, so treat the counts as indicative.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path

from app.config import get_settings
from app.journals.factory import build_journal_catalog
from app.review import ReviewInput, ReviewReport
from app.review.factory import build_review_council
from app.revision import RevisionInput, apply_edits
from app.revision.factory import build_revision_agent
from evals.council_variance import _manuscript


def _spot(issue) -> tuple[str, str]:
    return issue.criterion, issue.section.casefold()


def edited_section(manuscript, op) -> str:
    """The section name (as the council names sections) an edit changed."""
    if op.op == "add_section":
        return op.heading.casefold()
    if op.part.startswith("section:"):
        return manuscript.sections[int(op.part.split(":")[1])].heading.casefold()
    return op.part.casefold()  # abstract, title, keywords


def compare(before: ReviewReport, after: ReviewReport, targeted: set[str], edited_sections: set[str]) -> dict:
    after_spots = {_spot(i) for i in after.issues}
    before_spots = {_spot(i) for i in before.issues}
    by_id = {i.id: i for i in before.issues}
    fixed = sorted(i for i in targeted if i in by_id and _spot(by_id[i]) not in after_spots)
    new = [i for i in after.issues if i.section.casefold() in edited_sections and _spot(i) not in before_spots]
    criteria = {c.id: (c.score, next((x.score for x in after.criteria if x.id == c.id), None)) for c in before.criteria
                if c.score is not None}
    return {
        "overall": [before.overall, after.overall], "passed": [before.passed, after.passed],
        "issues": [len(before.issues), len(after.issues)],
        "targeted": sorted(targeted), "fixed": fixed,
        "fixed_share": round(len(fixed) / len(targeted), 2) if targeted else None,
        "new_issues": [f"{i.id} [{i.section}] {i.problem}" for i in new],
        "criteria": {k: v for k, v in criteria.items()},
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper", nargs="?", type=Path, help="A paper file (default: the built-in sample)")
    parser.add_argument("--journal", default=None)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    settings = get_settings()
    council, reviser = build_review_council(settings), build_revision_agent(settings)
    requirements = build_journal_catalog(settings).resolve(args.journal)
    manuscript = await _manuscript(args.paper, requirements)

    started = time.monotonic()
    before = await council.review(ReviewInput(manuscript=manuscript, requirements=requirements,
                                              session_id="eval", version_id="before"))
    print(f"before: {before.headline()}")
    proposal = await reviser.propose(RevisionInput(manuscript=manuscript, issues=list(before.issues),
                                                   failed=before.failed_criteria), print)
    if proposal.unavailable:
        raise SystemExit(proposal.unavailable)
    for e in proposal.edits:
        print(f"  {e.id} {e.title} ← {', '.join(e.addresses)}")
    for n in proposal.not_addressed:
        print(f"  not addressed {n.id}: {n.reason}")
    revised = apply_edits(manuscript, proposal.edits)
    edited_sections = {edited_section(manuscript, e.operation) for e in proposal.edits}
    after = await council.review(ReviewInput(manuscript=revised, requirements=requirements,
                                             session_id="eval", version_id="after"))
    print(f"after:  {after.headline()}")

    result = compare(before, after, {a for e in proposal.edits for a in e.addresses}, edited_sections)
    result["edits"] = [{"id": e.id, "title": e.title, "addresses": e.addresses, "before": e.before, "after": e.after}
                       for e in proposal.edits]
    result["seconds"] = round(time.monotonic() - started)
    print(f"\noverall {result['overall'][0]} → {result['overall'][1]}; targeted {len(result['targeted'])}, "
          f"fixed {len(result['fixed'])} ({result['fixed_share']}); new issues in edited sections: "
          f"{len(result['new_issues'])}")
    for line in result["new_issues"]:
        print(f"  new: {line}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
