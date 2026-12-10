"""
Similarity — the plagiarism / novelty check as the workflow sees it.

    SimilarityEngine     check(manuscript, version_id, only_parts?) → SimilarityReport
    SimilarityReport     findings with sources and labels (rewrite / cite / retain is a human decision)

The detection itself lives in the separate similarity-service; an adapter
maps its report onto these models.
"""

from app.similarity.models import SimilarityFinding, SimilarityReport
from app.similarity.ports import SimilarityEngine

__all__ = ["SimilarityEngine", "SimilarityFinding", "SimilarityReport"]
