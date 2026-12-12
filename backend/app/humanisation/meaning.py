"""
meaning.py — Does the rewrite still say the same thing?
=========================================================
Cosine similarity of sentence embeddings of the original and the rewritten
paragraph (one batch call per section). Below the threshold the rewrite is
rejected. With no embedding model configured the similarity is not measured
(None) — the deterministic checks still apply, and the user is told.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from typing import Any, Optional


class MeaningCheck(ABC):
    @property
    def available(self) -> bool:
        return True

    @abstractmethod
    async def similarities(self, pairs: list[tuple[str, str]]) -> list[Optional[float]]:
        """Similarity in [−1, 1] for each (original, rewrite) pair; None when it could not be measured."""


class NoMeaningCheck(MeaningCheck):
    @property
    def available(self) -> bool:
        return False

    async def similarities(self, pairs: list[tuple[str, str]]) -> list[Optional[float]]:
        return [None] * len(pairs)


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


class EmbeddingMeaningCheck(MeaningCheck):
    """Any LangChain `Embeddings` (Gemini, OpenAI, ...)."""

    def __init__(self, embeddings: Any) -> None:
        self._embeddings = embeddings

    async def similarities(self, pairs: list[tuple[str, str]]) -> list[Optional[float]]:
        if not pairs:
            return []
        vectors = await self._embeddings.aembed_documents([t for pair in pairs for t in pair])
        return [round(cosine(vectors[2 * i], vectors[2 * i + 1]), 3) for i in range(len(pairs))]
