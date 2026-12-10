"""
factory.py — Build the configured similarity engine
======================================================
Selected by `settings.similarity.backend`. To connect the similarity-service:
implement SimilarityEngine in adapters.py (HTTP client for its job API,
mapping its report onto SimilarityReport) and register a builder below.
"""

from __future__ import annotations

from typing import Callable

from app.config import Settings
from app.similarity.adapters import UnavailableSimilarityEngine
from app.similarity.ports import SimilarityEngine

_BUILDERS: dict[str, Callable[[Settings], SimilarityEngine]] = {
    "none": lambda settings: UnavailableSimilarityEngine(),
}


def build_similarity_engine(settings: Settings) -> SimilarityEngine:
    return _BUILDERS[settings.similarity.backend](settings)
