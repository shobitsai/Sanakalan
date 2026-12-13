"""
reviewer.py — Claude reviews the evidence the verifier found.

Claude sees the uploaded paper's title and claims and, per source, the aligned passage pairs with
their scores. It labels each source and explains why, and it may ask for follow-up searches
(e.g. for a claim with no evidence yet, or to find the original of a copy it recognises).

Claude never decides alone: the pipeline flags a source only if code-computed evidence exists AND
Claude's label is copied / paraphrased / same_idea (or the copying is verbatim, see pipeline.py).
"""

import json
import logging

from plagiarism.models import ExtractionResult, MatchResult
from plagiarism.llm.claude import ask_json

logger = logging.getLogger(__name__)

VERDICTS = ["copied", "paraphrased", "same_idea", "related", "unrelated"]

_SYSTEM = """
You are the reviewer in an academic plagiarism and originality check. A false accusation harms a
researcher, and a missed copy harms the field, so judge strictly from the evidence given.

You get the uploaded paper's title and claims, then candidate sources. Each source has evidence:
pairs of (uploaded passage, source passage) with a semantic score (sentence-embedding cosine) and
a lexical score (share of the uploaded sentence's 5-word sequences that occur in the source).
document_similarity is the SPECTER2 similarity of the two papers as a whole.

Label each source:
- copied: uploaded passages reproduce the source's wording (lexical scores high), with no quotation.
- paraphrased: the same sentences/content reworded, passage by passage.
- same_idea: the uploaded paper's core contribution (method or finding) is already in the source,
  described differently. Shared background, shared field or standard techniques are NOT enough.
- related: same topic or technique, but the uploaded paper's contribution is not in the source.
- unrelated: the match is spurious.
A source with no evidence pairs can be at most "related" unless document_similarity alone shows,
together with its title and abstract, that it presents the same contribution.

reasoning: 2-3 sentences naming the specific overlapping content (or why it is only related).
summary: 1-2 sentences on the uploaded paper's originality overall.
In reasoning and summary, refer to sources by their title, never by index number.
follow_up_queries: up to 3 new search queries ONLY if a claim may come from prior work that the
sources below don't cover (e.g. you recognise the idea under another name). Otherwise [].
""".strip()

_SCHEMA = {
    "type": "object",
    "properties": {
        "sources": {"type": "array", "items": {"type": "object", "properties": {
            "index": {"type": "integer"},
            "verdict": {"type": "string", "enum": VERDICTS},
            "reasoning": {"type": "string"}}, "required": ["index", "verdict", "reasoning"]}},
        "summary": {"type": "string"},
        "follow_up_queries": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["sources", "summary", "follow_up_queries"],
}


def _source_block(i: int, m: MatchResult) -> str:
    ev = [{"uploaded": e.upload_passage, "source": e.source_passage,
           "semantic": e.semantic_score, "lexical": e.lexical_score} for e in m.evidence[:8]]
    return (f'<source index="{i}">\n'
            f"title: {m.matched_paper_title}\nfound_via: {m.matched_source}\nurl: {m.matched_paper_url}\n"
            f"document_similarity: {m.similarity_score}\nfull_text_checked: {m.full_text_checked}\n"
            f"abstract: {(m.matched_paper_abstract or '')[:1500]}\n"
            f"evidence: {json.dumps(ev, ensure_ascii=False)}\n</source>")


def review_sources(ex: ExtractionResult, verified: list[MatchResult]) -> tuple[dict[int, tuple[str, str]], str, list[str]]:
    """{index: (verdict, reasoning)}, overall summary, follow-up queries."""
    if not verified:
        return {}, "", []
    claims = "\n".join(f"- {c}" for c in ex.claims)
    prompt = (f"<document>\ntitle: {ex.extracted_title}\nclaims:\n{claims}\n</document>\n\n"
              + "\n\n".join(_source_block(i, m) for i, m in enumerate(verified)))
    out = ask_json(_SYSTEM, prompt, _SCHEMA)
    labels = {s["index"]: (s["verdict"], s["reasoning"]) for s in out["sources"]
              if 0 <= s.get("index", -1) < len(verified) and s.get("verdict") in VERDICTS}
    return labels, out["summary"], [q for q in out["follow_up_queries"] if q.strip()][:3]


_FINAL_SYSTEM = """
You give the final, aggregated plagiarism result for an academic paper, after the evidence has been
collected and every source reviewed. You get the paper's title and claims, the measured text-match
percentage (share of the paper's words in sentences that match a flagged source, copied or
reworded), and the flagged sources with their verdict, what the flag rests on and sample evidence.

plagiarism_percent (0-100): how much of the paper is not the authors' own work. Start from the
measured text match, and raise it when the paper's core contribution itself is taken from a source
(e.g. the same method or idea under a new name, with little shared wording), estimating the share
of the paper's contributions that are not original. Do not lower it below the measured text match.
summary: 1-2 plain sentences for any reader: what was found and where. Name sources by their
title, never by number or index.
""".strip()

_FINAL_SCHEMA = {
    "type": "object",
    "properties": {"plagiarism_percent": {"type": "number"}, "summary": {"type": "string"}},
    "required": ["plagiarism_percent", "summary"],
}


def final_verdict(ex: ExtractionResult, flagged: list[MatchResult], text_match_percent: float) -> tuple[float, str]:
    """Claude's aggregated plagiarism percentage and summary for the whole paper."""
    claims = "\n".join(f"- {c}" for c in ex.claims)
    sources = "\n\n".join(
        f'<source title="{m.matched_paper_title}">\nverdict: {m.verdict}\nbasis: {m.basis}\n'
        f"matching passages: {len(m.evidence)}\nreasoning: {m.ai_reasoning}\n"
        f"sample: {json.dumps([e.upload_passage for e in m.evidence[:3]], ensure_ascii=False)}\n</source>"
        for m in flagged)
    out = ask_json(_FINAL_SYSTEM,
                   f"<document>\ntitle: {ex.extracted_title}\nclaims:\n{claims}\n</document>\n\n"
                   f"measured text match: {text_match_percent:.1f}%\n\n{sources}", _FINAL_SCHEMA)
    return float(out["plagiarism_percent"]), out["summary"].strip()
