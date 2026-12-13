"""
Similarity — the plagiarism / novelty check as the workflow sees it.

    SimilarityEngine     check(manuscript, version_id, only_parts?) → SimilarityReport
    SimilarityReport     findings with sources and labels (rewrite / cite / retain is a human decision)

The detection itself is the plagiarism checker in plagiarism/ (by K Rohit Reddy);
app/similarity/checker.py maps its report onto these models.
"""

from app.similarity.models import CheckedSource, FlaggedSource, SimilarityFinding, SimilarityReport
from app.similarity.ports import SimilarityEngine

__all__ = ["CheckedSource", "FlaggedSource", "SimilarityEngine", "SimilarityFinding", "SimilarityReport"]
