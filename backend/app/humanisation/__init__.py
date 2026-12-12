"""Humanisation (Phase 6): an opt-in readability pass that must not change what the paper says.

Citations, math and LaTeX are locked as tokens (protect.py), every rewrite is
checked deterministically (tokens, numbers, length) and for meaning
(embeddings), and the user accepts or rejects each section's rewrite.
It is a style pass, not a tool to evade AI detectors.
"""

from app.humanisation.apply import HumanisationApplyError, apply_style
from app.humanisation.humaniser import Humaniser, StyleHumaniser, StyleRules, UnavailableHumaniser
from app.humanisation.meaning import EmbeddingMeaningCheck, MeaningCheck, NoMeaningCheck
from app.humanisation.models import HumanisationProposal, ParagraphChange, PartChange, StyleRewrite
from app.humanisation.protect import Protected, TokenError, protect, restore
from app.humanisation.rewriter import LLMStyleRewriter, StyleRewriter

__all__ = [
    "EmbeddingMeaningCheck", "HumanisationApplyError", "HumanisationProposal", "Humaniser", "LLMStyleRewriter",
    "MeaningCheck", "NoMeaningCheck", "ParagraphChange", "PartChange", "Protected", "StyleHumaniser", "StyleRewrite",
    "StyleRewriter", "StyleRules", "TokenError", "UnavailableHumaniser", "apply_style", "protect", "restore",
]
