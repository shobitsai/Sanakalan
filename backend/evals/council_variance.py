"""
council_variance.py — How stable are the LLM Council's scores? (Phase 4 exit criterion)
==========================================================================================
Reviews the same paper N times with the configured council (real models, real
cost) and reports, per criterion, the mean and spread of the council's score
across runs, plus the overall score's standard deviation.

    cd backend
    uv run python -m evals.council_variance                     # the built-in sample paper, 3 runs
    uv run python -m evals.council_variance paper.pdf --runs 5  # any paper the app can read
    uv run python -m evals.council_variance --journal ieee --out variance.json

Not part of the test suite (it calls the providers); results go to stdout and,
with --out, to a JSON file to keep with the evaluation notes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Optional

from app.config import get_settings
from app.documents.factory import build_document_processor
from app.documents.models import Manuscript, Section
from app.journals.factory import build_journal_catalog
from app.llm import build_llm_provider
from app.review import ReviewInput, ReviewReport
from app.review.factory import build_review_council
from app.review.rubric import CRITERIA

SAMPLE = Manuscript(
    content_format="plain", title="Edge Caching for Video Streaming",
    abstract=("We study caching of popular video segments at edge servers to reduce start-up latency. "
              "A least-recently-used cache at each base station serves repeated requests locally. "
              "In a simulation with 1,000 users, median start-up latency fell by 20%."),
    keywords=["edge caching", "video streaming", "latency"],
    sections=[
        Section(heading="Introduction", source_heading="1 Introduction",
                content="Video dominates mobile traffic [1]. Fetching every segment from the origin adds latency. "
                        "We ask whether a simple edge cache helps."),
        Section(heading="Method", source_heading="2 Method",
                content="Each base station keeps an LRU cache of video segments. We simulate 1,000 users requesting "
                        "videos drawn from a Zipf distribution. Cache size is a tunable parameter."),
        Section(heading="Results", source_heading="3 Results",
                content="Median start-up latency fell from 1.5 s to 1.2 s (20%). Hit ratio was 41%."),
        Section(heading="Conclusion", source_heading="4 Conclusion", content="Edge caching reduces latency."),
    ],
    references=["A. Author, Mobile video traffic, 2020.", "B. Author, Caching at the edge, 2021."],
)


async def _manuscript(path: Optional[Path], requirements) -> Manuscript:
    if path is None:
        return SAMPLE
    settings = get_settings()
    processor = build_document_processor(settings, build_llm_provider(settings))
    structured = await processor.process_file(path.name, path.read_bytes(), requirements.structure)
    return structured.manuscript


def _summary(reports: list[ReviewReport]) -> dict:
    done = [r for r in reports if r.available]
    criteria = {}
    for cid, criterion in CRITERIA.items():
        scores = [c.score for r in done for c in r.criteria if c.id == cid and c.score is not None]
        if scores:
            criteria[cid] = {"name": criterion.name, "scores": scores, "mean": round(statistics.mean(scores), 2),
                             "range": round(max(scores) - min(scores), 2),
                             "stdev": round(statistics.stdev(scores), 2) if len(scores) > 1 else 0.0}
    overall = [r.overall for r in done if r.overall is not None]
    verdicts = [r.passed for r in done]
    return {
        "runs": len(reports), "completed": len(done),
        "overall": {"scores": overall, "mean": round(statistics.mean(overall), 2) if overall else None,
                    "stdev": round(statistics.stdev(overall), 2) if len(overall) > 1 else 0.0},
        "same_verdict_every_run": len(set(verdicts)) <= 1,
        "failed_criteria_per_run": [[c.id for c in r.failed_criteria] for r in done],
        "issues_per_run": [len(r.issues) for r in done],
        "criteria": criteria,
        "reviewers": sorted({x.model for r in reports for x in r.reviewers}),
        "tokens": sum(r.usage.input_tokens + r.usage.output_tokens for r in reports),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper", nargs="?", type=Path, help="A paper file (default: the built-in sample)")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--journal", default=None, help="Journal profile id (default: the configured default)")
    parser.add_argument("--out", type=Path, help="Write the summary as JSON here too")
    args = parser.parse_args()

    settings = get_settings()
    council = build_review_council(settings)
    requirements = build_journal_catalog(settings).resolve(args.journal)
    manuscript = await _manuscript(args.paper, requirements)
    reports = []
    for n in range(1, args.runs + 1):
        started = time.monotonic()
        report = await council.review(ReviewInput(manuscript=manuscript, requirements=requirements,
                                                  session_id="eval", version_id="eval"))
        print(f"run {n}: {report.headline()}  ({time.monotonic() - started:.0f}s)")
        reports.append(report)

    summary = _summary(reports)
    print(f"\noverall: {summary['overall']['scores']} → mean {summary['overall']['mean']}, "
          f"stdev {summary['overall']['stdev']}; same pass/fail verdict every run: {summary['same_verdict_every_run']}")
    print(f"{'criterion':28} {'scores':22} {'mean':>5} {'range':>6} {'stdev':>6}")
    for c in summary["criteria"].values():
        print(f"{c['name']:28} {str(c['scores']):22} {c['mean']:>5} {c['range']:>6} {c['stdev']:>6}")
    print(f"\n{summary['tokens']:,} tokens in total; reviewers: {', '.join(summary['reviewers'])}")
    if args.out:
        args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
