"""
humanisation_quality.py — Is the readability pass safe and useful? (Phase 6 eval)
====================================================================================
Runs the configured humanisation pass on a paper (nothing is applied) and
reports, over the rewritten paragraphs:

* token preservation — every citation, LaTeX command, math span, URL and
  placeholder of the original is in the rewrite exactly as often (must be 100%)
* numbers preserved — the same numbers, exactly as often (must be 100%)
* meaning similarity — min / mean (embeddings; threshold in settings)
* reading ease before → after (Flesch, information), length change
* how many paragraphs were kept, and why

    cd backend
    uv run python -m evals.humanisation_quality                  # the built-in sample paper
    uv run python -m evals.humanisation_quality paper.pdf --out humanisation.json

Real models, real cost: one call per section (two when a paragraph fails a check).
Human preference on a sample is the other half of this eval: read the
before/after pairs in the --out file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from collections import Counter
from pathlib import Path

from app.config import get_settings
from app.humanisation import protect
from app.humanisation.checks import numbers_changed, words
from app.humanisation.factory import build_humaniser
from app.journals.factory import build_journal_catalog
from evals.council_variance import _manuscript


def _spans_kept(before: str, after: str) -> bool:
    """The rewrite has exactly the original's locked spans (recomputed independently of restore())."""
    return Counter(protect(after).spans) == Counter(protect(before).spans)


def _mean(values: list[float]):
    return round(statistics.mean(values), 3) if values else None


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper", nargs="?", type=Path, help="A paper file (default: the built-in sample)")
    parser.add_argument("--journal", default=None)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    settings = get_settings()
    humaniser = build_humaniser(settings)
    manuscript = await _manuscript(args.paper, build_journal_catalog(settings).resolve(args.journal))
    started = time.monotonic()
    proposal = await humaniser.propose(manuscript, print)
    if proposal.unavailable:
        raise SystemExit(proposal.unavailable)

    rewritten = [p for part in proposal.parts for p in part.changed()]
    kept = [p for part in proposal.parts for p in part.paragraphs if p.kept]
    skipped = [s for part in proposal.parts for s in part.skipped]
    similarities = [p.similarity for p in rewritten if p.similarity is not None]
    eases = [(p.ease_before, p.ease_after) for p in rewritten if p.ease_before is not None and p.ease_after is not None]
    result = {
        "paragraphs_rewritten": len(rewritten), "paragraphs_kept": len(kept), "paragraphs_skipped": len(skipped),
        "token_preservation": (sum(_spans_kept(p.before, p.after) for p in rewritten) / len(rewritten)) if rewritten else None,
        "numbers_preserved": (sum(numbers_changed(p.before, p.after) is None for p in rewritten) / len(rewritten))
        if rewritten else None,
        "similarity_min": min(similarities) if similarities else None, "similarity_mean": _mean(similarities),
        "reading_ease_before": _mean([b for b, _ in eases]), "reading_ease_after": _mean([a for _, a in eases]),
        "length_ratio": round(sum(words(p.after) for p in rewritten) / max(sum(words(p.before) for p in rewritten), 1), 3),
        "second_attempts": sum(p.attempts > 1 for p in rewritten),
        "kept_reasons": [f"{part.label} ¶{p.number}: {p.kept}" for part in proposal.parts for p in part.paragraphs if p.kept],
        "tokens": {"input": proposal.input_tokens, "output": proposal.output_tokens},
        "seconds": round(time.monotonic() - started),
        "pairs": [{"part": part.label, "paragraph": p.number, "similarity": p.similarity, "before": p.before,
                   "after": p.after} for part in proposal.parts for p in part.changed()],
    }
    for key, value in result.items():
        if key not in ("pairs", "kept_reasons"):
            print(f"{key}: {value}")
    for line in result["kept_reasons"]:
        print(f"  kept: {line}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
