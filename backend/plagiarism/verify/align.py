"""
align.py — line the uploaded paper up with a source, sentence by sentence.

For every uploaded sentence:
  lexical   share of its 5-word sequences that occur in the source (copying)
  semantic  best sentence-embedding cosine against any source sentence (paraphrase)
Pairs above LEXICAL_THRESHOLD or TIER2_THRESHOLD become Evidence the reviewer and user can read.
"""

import logging
import re

import numpy as np

from plagiarism.config import get_settings
from plagiarism.models import Evidence

logger = logging.getLogger(__name__)
settings = get_settings()


# ── Alignment ───────────────────────────────────────────────────────────

_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9])")


def sentences(text: str, min_words: int = 6, max_words: int = 90) -> list[str]:
    flat = re.sub(r"-\n(?=[a-z])", "", text)        # re-join hyphenated line breaks
    flat = re.sub(r"\s+", " ", flat)
    out = []
    for s in _SENT_SPLIT.split(flat):
        n = len(s.split())
        if min_words <= n <= max_words:
            out.append(s.strip())
    return out


def _words(s: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", s.lower())


def _shingles(words: list[str], k: int = 5) -> set[tuple[str, ...]]:
    return {tuple(words[i:i + k]) for i in range(len(words) - k + 1)}


_st_model = None


def _sentence_model():
    global _st_model
    if _st_model is None:
        from sentence_transformers import SentenceTransformer
        logger.info("Loading sentence model %s", settings.SENTENCE_MODEL)
        _st_model = SentenceTransformer(settings.SENTENCE_MODEL, device="cpu")
    return _st_model


def embed(texts: list[str]) -> np.ndarray:
    return _sentence_model().encode(texts, batch_size=64, normalize_embeddings=True,
                                    show_progress_bar=False)


def align(upload_sents: list[str], upload_vecs: np.ndarray, source_text: str,
          max_pairs: int | None = None) -> list[Evidence]:
    """Evidence pairs between the uploaded sentences and one source's text."""
    src = sentences(source_text)[:settings.MAX_SOURCE_SENTENCES]
    if not src or not upload_sents:
        return []
    src_vecs = embed(src)
    sims = upload_vecs @ src_vecs.T                         # (n_upload, n_src) cosine

    src_word_lists = [_words(s) for s in src]
    src_shingles = [_shingles(w) for w in src_word_lists]
    doc_shingles = set().union(*src_shingles)

    pairs: list[Evidence] = []
    for i, sent in enumerate(upload_sents):
        sh = _shingles(_words(sent))
        lexical = len(sh & doc_shingles) / len(sh) if sh else 0.0
        j_sem = int(np.argmax(sims[i]))
        semantic = float(sims[i, j_sem])
        if lexical >= settings.LEXICAL_THRESHOLD:
            j = max(range(len(src)), key=lambda k: len(sh & src_shingles[k]))  # where the words are
        elif semantic >= settings.TIER2_THRESHOLD:
            j = j_sem
        else:
            continue
        pairs.append(Evidence(upload_passage=sent, source_passage=src[j],
                              semantic_score=round(semantic, 4), lexical_score=round(lexical, 4)))
    pairs.sort(key=lambda e: max(e.lexical_score, e.semantic_score), reverse=True)
    return pairs[:max_pairs or settings.MAX_EVIDENCE_PAIRS]
