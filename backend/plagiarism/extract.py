"""
extract.py — PDF → title, abstract, claims, search hints.

Text comes out of the PDF locally (PyMuPDF). Claude reads it and returns the title, the claims
that make the paper original, keyword search queries and distinctive sentences for exact-phrase
web search. The abstract is taken from the PDF text itself whenever an "Abstract" section can be
found, because an LLM "copying" an abstract verbatim can silently change words, which hides
exact plagiarism.

Flow:  PDF bytes -> local text -> Claude (structured JSON) -> ExtractionResult
"""

import logging
import re

import fitz  # PyMuPDF

from plagiarism.config import get_settings
from plagiarism.models import ExtractionResult
from plagiarism.llm.claude import ask_json

logger = logging.getLogger(__name__)

settings = get_settings()

_SYSTEM = """
You read research papers for an academic-integrity checker. From the paper (in <document>, or the file paper.pdf):
1. title: the paper's exact title.
2. abstract: the abstract, copied exactly, word for word (empty string if there is none).
3. claims: the 3-6 contributions that make THIS paper original (its method, findings, numbers),
   each one standalone sentence. Skip background, related work and boilerplate.
4. search_queries: 4-6 short keyword queries (under 12 words each) that would find prior work
   making the same contributions in Semantic Scholar, OpenAlex, arXiv or a web search engine.
   Include the method's core idea in generic terms, not only the paper's own names for things.
5. key_sentences: 3-5 sentences copied exactly from the paper that are distinctive enough that
   finding them word for word elsewhere would indicate copying (specific results or definitions,
   not generic statements).
""".strip()

_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "abstract": {"type": "string"},
        "claims": {"type": "array", "items": {"type": "string"}},
        "search_queries": {"type": "array", "items": {"type": "string"}},
        "key_sentences": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "abstract", "claims", "search_queries", "key_sentences"],
}

_ABSTRACT_RE = re.compile(
    r"\babstract\b[\s.:—-]*\n?(?P<body>.+?)(?=\n\s*(?:keywords|index terms|\d+\.?\s+introduction|i\.?\s+introduction|introduction)\b)",
    re.I | re.S,
)


def pdf_text(pdf_bytes: bytes) -> str:
    """Locally extract text from raw PDF bytes using PyMuPDF."""
    try:
        with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
            return "\n".join(page.get_text() for page in doc)
    except Exception as e:
        raise RuntimeError(f"Could not read the PDF: {e}") from e


def _normalise(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def find_abstract(text: str) -> str | None:
    """The abstract as printed in the PDF, if an Abstract section ends at Keywords/Introduction."""
    m = _ABSTRACT_RE.search(text[:20_000])
    if not m:
        return None
    body = _normalise(m.group("body"))
    return body if 200 <= len(body) <= 5000 else None


def extract_document(pdf_bytes: bytes, text: str | None = None) -> ExtractionResult:
    text = text if text is not None else pdf_text(pdf_bytes)
    if settings.EXTRACT_MODE == "pdf":  # Claude reads the PDF itself (also works for scanned papers)
        out = ask_json(_SYSTEM, "The paper is the file paper.pdf in your working folder. Read it with the "
                                "Read tool (all pages), then answer.", _SCHEMA, pdf=pdf_bytes)
    else:
        if len(_normalise(text)) < 200:
            raise RuntimeError("The PDF has almost no extractable text (is it a scanned image?). "
                               "Set EXTRACT_MODE=pdf to let Claude read the page images.")
        if len(text) > settings.MAX_PAPER_CHARS:
            logger.warning("Paper text is %d chars; using the first %d", len(text), settings.MAX_PAPER_CHARS)
            text = text[:settings.MAX_PAPER_CHARS]
        out = ask_json(_SYSTEM, f"<document>\n{text}\n</document>", _SCHEMA)

    flat = _normalise(text).lower()
    key_sentences = [s for s in out["key_sentences"] if _normalise(s).lower() in flat]
    abstract = find_abstract(text) or _normalise(out["abstract"])
    claims = [c for c in out["claims"] if c.strip()] or [abstract]

    result = ExtractionResult(
        extracted_title=_normalise(out["title"]),
        extracted_abstract=abstract,
        claims=claims,
        search_queries=[q for q in out["search_queries"] if q.strip()][:6],
        key_sentences=key_sentences[:5],
    )
    logger.info("Extraction: abstract %d chars, %d claims, %d queries, %d key sentences",
                len(result.extracted_abstract), len(result.claims),
                len(result.search_queries), len(result.key_sentences))
    return result
