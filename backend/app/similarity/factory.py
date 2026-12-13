"""
factory.py — Build the configured similarity engine
======================================================
Selected by `settings.similarity.backend` (SIMILARITY__BACKEND): "none" records every
check as not run; "checker" runs the plagiarism checker in plagiarism/ (checker.py).
"""

from __future__ import annotations

from typing import Callable

from app.config import Settings
from app.similarity.adapters import UnavailableSimilarityEngine
from app.similarity.ports import SimilarityEngine

def _checker(settings: Settings) -> SimilarityEngine:
    from app.similarity.checker import PlagiarismCheckerEngine

    return PlagiarismCheckerEngine(timeout_seconds=settings.similarity.timeout_seconds)


_BUILDERS: dict[str, Callable[[Settings], SimilarityEngine]] = {
    "none": lambda settings: UnavailableSimilarityEngine(),
    "checker": _checker,  # plagiarism/ — Semantic Scholar + web search, compared sentence by sentence
}


def build_similarity_engine(settings: Settings) -> SimilarityEngine:
    return _BUILDERS[settings.similarity.backend](settings)
