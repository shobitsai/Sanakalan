"""
web_agent.py — a bounded web-verification agent (Tavily search + extract).

Runs after the fixed search sweep. Claude gets the paper's claims, what the sweep already
verified, and three read-only tools:

  web_search(query, exact)  Tavily web search; exact=True searches a quoted phrase, to find
                            copies of a sentence anywhere
  compare(url)              our code fetches the page (PDF/HTML, Tavily Extract as fallback),
                            aligns it with the paper passage by passage, returns the evidence
  finish(findings)          ends the run with a verdict per compared URL

Guardrails: no other tools; a step and page budget; page text is passed as untrusted data;
findings are accepted only for URLs the agent actually compared, and the pipeline still flags a
source only when the evidence computed by code supports it.
"""

import json
import logging
from typing import Callable

import numpy as np

from plagiarism.config import get_settings
from plagiarism.models import CandidatePaper, ExtractionResult, MatchResult
from plagiarism.search import web
from plagiarism.review.reviewer import VERDICTS
from plagiarism.llm.claude import ask_json
from plagiarism.verify.align import align
from plagiarism.verify.fetch import _public_http_url, fetch_full_text

logger = logging.getLogger(__name__)
settings = get_settings()

MAX_STEPS = settings.AGENT_MAX_STEPS
MAX_COMPARES = settings.AGENT_MAX_COMPARES
MAX_SEARCHES = settings.AGENT_MAX_SEARCHES

_SYSTEM = f"""
You are the web-verification agent of an academic plagiarism and originality checker. A fixed
search sweep has already run; your job is to find what it missed: copies of the paper's
sentences anywhere on the web, and prior work that already contains its claimed contributions
(possibly under another name).

Each turn, return tool calls (several at once is fine) or finish:
- web_search {{"query": str, "exact": bool}}: exact=true searches the text as a quoted phrase
  (use 8-25 distinctive words copied from the paper); exact=false is a keyword search.
- compare {{"url": str}}: opens the page and aligns it with the paper; returns evidence pairs
  (semantic = meaning similarity, lexical = share of the paper sentence's 5-word sequences
  found on the page). Only compare promising results.
- set finish=true with findings: one entry per compared URL that matters, verdict one of
  {VERDICTS} and 1-2 sentences of reasoning grounded in the evidence pairs.

Budget (from configuration): {MAX_STEPS} turns, {MAX_COMPARES} compares, {MAX_SEARCHES} searches. Do not compare URLs
listed as already verified. Finish early when the claims are covered.
""".strip()

_SCHEMA = {
    "type": "object",
    "properties": {
        "tool_calls": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string", "enum": ["web_search", "compare"]},
            "query": {"type": "string"},
            "exact": {"type": "boolean"},
            "url": {"type": "string"}}, "required": ["name"]}},
        "finish": {"type": "boolean"},
        "findings": {"type": "array", "items": {"type": "object", "properties": {
            "url": {"type": "string"},
            "verdict": {"type": "string", "enum": VERDICTS},
            "reasoning": {"type": "string"}}, "required": ["url", "verdict", "reasoning"]}},
    },
    "required": ["tool_calls", "finish", "findings"],
}


def _page_text(url: str) -> str | None:
    """Full text of a page: our fetcher (follows PDF links), Tavily Extract as fallback."""
    if not _public_http_url(url):
        return None
    return fetch_full_text(CandidatePaper(paper_id=url, title=url, url=url, source="web"))


def run_web_agent(ex: ExtractionResult, sents: list[str], vecs: np.ndarray,
                  verified: list[MatchResult], hints: list[str],
                  on_status: Callable[[str], None]) -> list[MatchResult]:
    known = {m.matched_paper_url for m in verified if m.matched_paper_url}
    titles: dict[str, str] = {}
    compared: dict[str, MatchResult] = {}
    searches = 0

    already = "\n".join(f"- {m.matched_paper_title} ({m.matched_paper_url}): {m.verdict or 'unreviewed'}, "
                        f"{len(m.evidence)} evidence pairs" for m in verified) or "- none"
    transcript = [
        "<document>\n"
        f"title: {ex.extracted_title}\nabstract: {ex.extracted_abstract}\n"
        "claims:\n" + "\n".join(f"- {c}" for c in ex.claims) + "\n"
        "distinctive sentences:\n" + "\n".join(f"- {s}" for s in ex.key_sentences) + "\n</document>",
        f"Already verified by the sweep:\n{already}",
        "Reviewer's suggested searches: " + ("; ".join(hints) if hints else "none"),
    ]

    for step in range(MAX_STEPS):
        last = step == MAX_STEPS - 1
        prompt = "\n\n".join(transcript) + ("\n\n[Last turn: finish now with your findings.]" if last else "")
        out = ask_json(_SYSTEM, prompt, _SCHEMA)
        if out.get("finish") or last or not out.get("tool_calls"):
            for f in out.get("findings", []):
                m = compared.get(f.get("url"))
                if m is not None and f.get("verdict") in VERDICTS:
                    m.verdict, m.ai_reasoning = f["verdict"], f.get("reasoning")
            break

        results = []
        for call in out["tool_calls"][:6]:
            name = call.get("name")
            if name == "web_search" and call.get("query") and searches < MAX_SEARCHES:
                searches += 1
                exact = bool(call.get("exact"))
                on_status(f"[Web agent: searching {'exact phrase' if exact else 'web'}: {call['query'][:80]}]")
                hits = web.search(call["query"], exact=exact)
                for h in hits:
                    titles.setdefault(h.url, h.title)
                listing = [{"title": h.title, "url": h.url, "snippet": (h.abstract or "")[:300]} for h in hits[:8]]
                results.append(f"web_search {json.dumps(call['query'])} exact={exact}:\n"
                               f"<source>{json.dumps(listing, ensure_ascii=False)}</source>")
            elif name == "compare" and call.get("url"):
                url = call["url"]
                if url in known or url in compared:
                    results.append(f"compare {url}: already verified")
                    continue
                if len(compared) >= MAX_COMPARES:
                    results.append(f"compare {url}: compare budget used up")
                    continue
                on_status(f"[Web agent: opening {url[:90]}]")
                text = _page_text(url)
                evidence = align(sents, vecs, text) if text else []
                compared[url] = MatchResult(
                    source_text=ex.extracted_abstract,
                    matched_paper_title=titles.get(url, url), matched_paper_url=url,
                    similarity_score=0.0, is_flagged=False, matched_source="web_agent", found_by=["web_agent"],
                    evidence=evidence, full_text_checked=bool(text))
                pairs = [{"paper": e.upload_passage[:300], "page": e.source_passage[:300],
                          "semantic": e.semantic_score, "lexical": e.lexical_score} for e in evidence[:5]]
                results.append(f"compare {url}: " + ("could not open the page" if not text else
                               f"{len(evidence)} evidence pairs\n<source>{json.dumps(pairs, ensure_ascii=False)}</source>"))
            else:
                results.append(f"{name}: invalid call or budget used up")
        transcript.append(f"[turn {step + 1} results]\n" + "\n\n".join(results))

    logger.info("Web agent: %d searches, %d pages compared", searches, len(compared))
    return list(compared.values())
