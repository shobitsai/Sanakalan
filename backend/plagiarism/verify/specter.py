"""
specter.py — SPECTER2 whole-paper similarity (ranking only, never evidence on its own).

Local vectors use the [CLS] token through the proximity adapter, the same as Semantic Scholar's
stored specter_v2 vectors, so both kinds compare directly (an identical abstract scores 1.0).
"""

import logging

import adapters
import numpy as np
import torch
from adapters import AdapterSetup, AutoAdapterModel
from transformers import AutoTokenizer

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper, MatchResult

logger = logging.getLogger(__name__)
settings = get_settings()

_tokenizer = None
_model = None


def _load_specter2():
    """Load the base model + proximity adapter once per process (CPU)."""
    global _tokenizer, _model
    if _model is None:
        logger.info("Loading SPECTER2 (%s + %s)", settings.SPECTER2_BASE_MODEL, settings.SPECTER2_ADAPTER)
        _tokenizer = AutoTokenizer.from_pretrained(settings.SPECTER2_BASE_MODEL)
        _model = AutoAdapterModel.from_pretrained(settings.SPECTER2_BASE_MODEL)
        adapters.init(_model)
        _model.load_adapter(settings.SPECTER2_ADAPTER, source="hf", load_as="proximity")
        _model.eval()
    return _tokenizer, _model


def encode_texts(texts: list[str]) -> list[np.ndarray]:
    """768-dim SPECTER2 vectors ([CLS] token), one per text."""
    tokenizer, model = _load_specter2()
    vectors = []
    for text in texts:
        inputs = tokenizer(text, return_tensors="pt", truncation=True, max_length=512)
        with torch.no_grad(), AdapterSetup("proximity"):
            vectors.append(model(**inputs).last_hidden_state[0, 0, :].numpy())
    return vectors


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    norm = np.linalg.norm(a) * np.linalg.norm(b)
    return float(np.dot(a, b) / norm) if norm else 0.0


def score_documents(title: str, abstract: str, candidates: list[CandidatePaper]) -> list[MatchResult]:
    """Similarity of the paper (title [SEP] abstract) to every candidate with a vector or a real
    abstract (those are encoded locally). Highest first; flags are decided later, from evidence."""
    tokenizer, _ = _load_specter2()
    sep = tokenizer.sep_token
    scorable = [c for c in candidates if c.embedding or (c.abstract and len(c.abstract) >= 200)]
    missing = [c for c in scorable if not c.embedding]
    if missing:
        logger.info("Encoding %d candidates locally with SPECTER2", len(missing))
        for c, vec in zip(missing, encode_texts([f"{c.title}{sep}{c.abstract}" for c in missing])):
            c.embedding = vec.tolist()

    paper_vec = encode_texts([f"{title}{sep}{abstract}"])[0]
    results = [
        MatchResult(
            source_text=abstract,
            matched_paper_title=c.title,
            matched_paper_abstract=c.abstract,
            matched_paper_url=c.url,
            similarity_score=max(0.0, round(cosine_similarity(paper_vec, np.asarray(c.embedding)), 4)),
            is_flagged=False,
            matched_source=c.source,
        )
        for c in scorable
    ]
    results.sort(key=lambda m: m.similarity_score, reverse=True)
    return results
