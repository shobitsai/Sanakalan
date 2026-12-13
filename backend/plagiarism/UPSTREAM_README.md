# Semantic Plagiarism & Originality Checker

Checks a research paper (PDF) against published literature **and** the open web. It catches copied text, LLM-paraphrased text, and ideas re-published under a new name. Every flag comes with the matching passages side by side.

Built as the plagiarism component of the **Sankalan** research platform: `from plagiarism import analyze`.

---

## How a check works

```
PDF ─► 1. Extract (Claude) ─► 2. Discover, two lanes in parallel ───────────────► 3. Score ─► 4. Pre-screen
          title, abstract,       A: Semantic Scholar  search · full-text snippets   SPECTER2     align every
          claims, queries,          (1 req/s, keyed)  · SPECTER2 vectors (batch)    (ranking     abstract/snippet
          key sentences          B: Tavily web        keywords · exact phrases       only)        with the paper
                                    └─ merged: one record per work, "found by" kept
     ─► 5. Verify ─► 6. Review (Claude) ─► 7. Web agent (Tavily) ─► 8. Decide (code) ─► report
          open full text,    labels each source:  bounded search + compare   flag only with evidence
          align passage      copied / paraphrased  for what the sweep         (copied sentences, paraphrased
          by passage         / same_idea / related missed; only adds sources  passages, or a labelled judgement)
```

| Step | What it does | Where |
|---|---|---|
| Extract | Claude reads the PDF text (or the PDF file itself with `EXTRACT_MODE=pdf`, for scanned papers: ~4 s and ~5× the cost) and returns the title, claims, search queries and distinctive sentences. The **abstract is taken from the PDF itself**, never retyped by the LLM. | `plagiarism/extract.py` |
| Discover | **Lane A, Semantic Scholar:** relevance search, **full-text snippet search** (passages from papers' bodies), SPECTER2 vectors through `/paper/batch`. **Lane B, Tavily:** keyword search plus **exact-phrase** search of distinctive sentences, which finds copies anywhere. | `plagiarism/search/` |
| Score | SPECTER2 whole-paper similarity. **Used for ranking only**: in testing, unrelated papers score 0.93–0.96 too. | `plagiarism/verify/specter.py` |
| Verify | Fetch each shortlisted source's full text (open-access PDF, page, `citation_pdf_url`, Tavily Extract as fallback; private addresses are blocked). Align every sentence: **lexical** = share of its 5-word sequences found in the source; **semantic** = sentence-embedding similarity. | `plagiarism/verify/fetch.py`, `align.py` |
| Review | Claude reads the claims and each source's evidence pairs and labels the source, with reasoning. | `plagiarism/review/reviewer.py` |
| Web agent | Claude drives `web_search(query, exact)`, `compare(url)` and `finish` under a budget. It only adds sources, and its findings count only for pages it actually compared. | `plagiarism/review/web_agent.py` |
| Decide + score | Code has the last word: ≥ 2 copied sentences always flag. Claude's label flags only with matching passages, or, for idea-level matches, with near-identical papers (labelled *"Claude's judgement, verify manually"*). Mirrors of a flagged paper are folded under it as *"also found at"*. A last Claude call then gives the **aggregated plagiarism %**, which code bounds: never below the measured text match, and 0 with no flagged source. | `plagiarism/pipeline.py` |

### The LLM
Every LLM call goes through `plagiarism/llm/claude.py`. It runs the **Claude Code CLI** (`claude -p`, model `claude-sonnet-5-5`) with all of Claude's own tools, MCP servers and settings turned off: text in, schema-checked JSON out. The login comes from, in order:
1. the account linked through the app's **Connect Claude** card (stored in `backend/data/claude-config`);
2. the machine's own Claude Code login (`claude auth login`);
3. `ANTHROPIC_API_KEY` in the server environment. **Use this for a hosted, multi-user deployment**: a personal Claude subscription is meant for one person's own use.

---

## Test results

`backend/tests/run_synthetic.py` uses 20 papers posing as original submissions, all **renamed**:

| Group | Caught / clean |
|---|---|
| Copied word for word (Transformer, GAN, SPECTER, AlphaFold, LIGO) | 5/5 |
| LLM-paraphrased, method renamed (BERT, Adam, Sentence-BERT, ResNet, word2vec) | 5/5 |
| Hand-paraphrased (Transformer, ResNet) | 2/2 |
| Idea stolen under a new name (LoRA) | 1/1 |
| Copied web page (Wikipedia; only the web lane can see it) | 1/1 |
| **Original papers, must not be flagged** | **6/6 clean** |

Thresholds were calibrated from that run. True sources scored ≥ 0.889 per paraphrased sentence, while originals' closest coincidental pair scored 0.853, so `TIER2_THRESHOLD = 0.87`. Whole-paper similarity did **not** separate the groups (0.956 vs 0.957), so it is used only to rank and to support judgement-only flags (`TIER1_THRESHOLD = 0.93`).

---

## Setup

### Prerequisites
- **Python 3.10+**, **Node.js 20+**, **Redis** on `localhost:6379`
- **Claude Code CLI**: `npm install -g @anthropic-ai/claude-code`
- Keys: a **Semantic Scholar** API key and a **Tavily** API key (without Tavily, the web lane and agent are skipped)

### Backend
```powershell
cd backend
python -m venv venv; .\venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env      # then set SEMANTIC_SCHOLAR_API_KEY and TAVILY_API_KEY
python run.py               # API on http://127.0.0.1:8000 + Celery worker
```

### Frontend
```powershell
cd frontend
npm install
npm run dev                 # http://localhost:3000
```

### Connect Claude
Open the app. If the card says *Connected · this machine's Claude login*, you're done. Otherwise click **Connect Claude**, sign in at claude.ai in the tab that opens, and paste the code shown. The `/api/claude/*` routes answer only requests from the server machine, and the API binds to `127.0.0.1`.

### Configuration
Every limit and threshold is an environment variable, documented with its default in **`backend/.env.example`**:
- lanes (`SEARCH_LANES`);
- the Semantic Scholar rate limit and query counts;
- Tavily depth;
- the web-agent budget (`AGENT_MAX_STEPS`, `AGENT_MAX_COMPARES`, `AGENT_MAX_SEARCHES`);
- sources verified per check;
- fetch limits;
- thresholds.

---

## Using it from Sankalan (or any Python code)

```python
from plagiarism import analyze          # run from backend/ or add it to PYTHONPATH

report = analyze(pdf_bytes, on_status=print)   # FinalReport (pydantic)
report.is_novel                # False if any source is flagged
report.final_judgement         # 1-2 sentence summary
for s in report.verified_sources:            # most serious first
    s.is_flagged, s.verdict, s.basis          # e.g. True, "paraphrased", "paraphrased_passages"
    s.matched_paper_title, s.matched_paper_url, s.found_by, s.also_found_at
    s.evidence                 # [Evidence(upload_passage, source_passage, semantic_score, lexical_score)]
report.model_dump_json()       # the same JSON the web UI renders
```

`analyze()` needs no Redis or Celery. The `server/` package only wraps it for the web app: FastAPI upload, a Celery job, and live progress over Redis to Server-Sent Events.

### Everything the report provides
The web page shows only what a reader needs: a verdict, matching sources and their passages. An integration can use all of these fields (`plagiarism/models.py`).

**`FinalReport`**
| Field | Meaning |
|---|---|
| `plagiarism_percent` | **The headline score.** Claude's final aggregated plagiarism % over all the evidence: it counts copied/reworded text and raises it when the core idea is taken. Never below `text_match_percent`; 0 when nothing is flagged |
| `text_match_percent` | Measured: share of the paper's words in sentences that match a flagged source |
| `is_novel` | `False` if any source is flagged |
| `final_judgement` | Claude's 1–2 sentence summary, naming sources by title |
| `verified_sources` | `MatchResult` per source opened and compared, flagged first, most serious first (see below) |
| `sentences_checked` / `sentences_matched` | Sentences of the paper compared / matching a flagged source |
| `extracted_title`, `extracted_abstract` | Title from Claude; abstract taken from the PDF text |
| `claims` | 3–6 contributions Claude identified as the paper's own |
| `search_queries`, `key_sentences` | Keyword queries used, and sentences searched as exact phrases |
| `sources_searched` | Results per lane: `semantic_scholar`, `s2_fulltext`, `web`, `web_exact`, `web_agent` |
| `tier1_matches` | Top 30 candidates by whole-paper SPECTER2 similarity (topic ranking; **not** evidence) |
| `status`, `error_message` | `completed` or `error` |

**`MatchResult`** (one source)
| Field | Meaning |
|---|---|
| `is_flagged` | Decided by code: verbatim copying, Claude's label backed by passages, or a judgement on near-identical papers |
| `verdict` | `copied` · `paraphrased` · `same_idea` · `related` · `unrelated` |
| `basis` | What a flag rests on: `copied_text` · `paraphrased_passages` · `reviewer_judgement` (no matching sentences; verify manually) |
| `ai_reasoning` | Claude's 2–3 sentence explanation |
| `matched_paper_title`, `matched_paper_url`, `matched_paper_abstract` | The source |
| `matched_source`, `found_by` | Its record type, and which lanes found it (`semantic_scholar`, `web`, `web_agent`) |
| `also_found_at` | Other URLs carrying the same text (mirrors, copies, explainers) |
| `evidence` | `Evidence` pairs: `upload_passage`, `source_passage`, `semantic_score` (meaning similarity), `lexical_score` (share of shared 5-word sequences) |
| `similarity_score` | Whole-paper SPECTER2 similarity |
| `full_text_checked` | `False` if only the abstract and full-text snippets were available |

---

## Project layout

```
backend/
├── plagiarism/            the component
│   ├── __init__.py        analyze()
│   ├── config.py          every setting (.env)
│   ├── models.py          FinalReport, MatchResult, Evidence, ...
│   ├── pipeline.py        the 8 steps + decision rules
│   ├── extract.py         PDF → title, abstract, claims, queries
│   ├── llm/               claude.py (claude -p) · connect.py (Connect Claude login)
│   ├── search/            semantic_scholar.py · web.py (Tavily) · discovery.py
│   ├── verify/            fetch.py · align.py · specter.py
│   └── review/            reviewer.py · web_agent.py
├── server/                main.py (FastAPI) · worker.py · celery_app.py · telemetry.py
├── tests/                 test_core.py · run_synthetic.py · build_fixtures.py · synthetic_papers.py
└── run.py                 starts the API and the worker
frontend/src/app/          page.tsx · types.ts · components/ (ClaudeConnect, VerifiedSources, ...)
```

## Tests
```powershell
cd backend
python -m tests.test_core                       # no external APIs: alignment, decision rules, rate limiter, SPECTER2 pooling
python -m tests.run_synthetic --label run       # 20 papers end to end (needs Claude + keys; ~1 h, ~400 Tavily credits)
python -m tests.run_synthetic --only bert_llm original_tidal   # a subset
python -m tests.run_synthetic --lanes semantic_scholar          # one lane only
```
Each run writes `tests/out/results_<label>.json` and a full per-step record per paper in `tests/out/reports/<label>/`.

## Limits
- Only text is compared. Figures, tables, equations and scanned (image-only) PDFs are not.
- Paywalled full text is out of reach. Those sources are judged on their abstracts and on Semantic Scholar's full-text snippets (shown as *"abstract + snippets only"*).
- A check takes about 2–4 minutes. Most of that is Semantic Scholar's 1 request/second limit and its throttling.
- Idea-level flags with no matching sentences rest on Claude's judgement, and the report labels them that way.

## License
MIT
