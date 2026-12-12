# Sankalan 2.0

[![CI](https://github.com/rohan6891/Sankalaan/actions/workflows/ci.yml/badge.svg)](https://github.com/rohan6891/Sankalaan/actions/workflows/ci.yml)
[![LaTeX compiler](https://github.com/rohan6891/Sankalaan/actions/workflows/compiler.yml/badge.svg)](https://github.com/rohan6891/Sankalaan/actions/workflows/compiler.yml)

> Agents reason. Tools execute. The workflow coordinates.

Sankalan takes a research paper plus journal and user requirements and runs it through a
stateful, human-in-the-loop workflow: requirements & conflict resolution → plagiarism /
novelty analysis → LLM-council review → targeted revision → optional humanisation →
journal formatting → final validation → human approval. Every meaningful change creates an
immutable version, and every validation result belongs to the exact version it checked.

**Architecture in brief:** a modular monolith built to be split into services later. Each
bounded context (documents, journals, formatting, similarity, review, revision, workflow, …) sits
behind ports & adapters, implementations are chosen in one composition root, and contexts talk
through application services or a message-bus port (in-process today, RabbitMQ when scaling
needs it). Heavy dependencies already run as separate services (`latex-compiler`,
`similarity-service`).

---

## Folder structure

Status: ✅ in the repo · 🚧 planned (created when its phase starts) · 🔒 local only (git-ignored, never pushed)

Folders are created **as the implementation reaches them**, not up front. When the structure
changes, update this tree in the same commit (see [Conventions](#conventions)).

```
sankalan/
├── README.md                          ✅ this file — keep the tree current
├── Makefile                           ✅ one command per task: install, lock, lint, typecheck, test, migrate, dev, build
├── docker-compose.yml                 ✅ the whole app: UI, backend, compiler, similarity API + worker, Postgres, MinIO, Redis
├── .env.example                       ✅ infrastructure secrets + host ports
├── .python-version  .nvmrc            ✅ Python 3.13 · Node 24
├── uv.toml  ruff.toml                 ✅ shared uv settings · shared lint rules
├── .gitignore  .gitattributes         ✅
├── .claude/launch.json                ✅ dev-server preview config
├── THIRD_PARTY_NOTICES.md             ✅ attribution for vendored code
├── .github/workflows/                 ✅ ci.yml (lint, unit, integration, images) · compiler.yml (TeX Live image + tests)
│
├── DEVELOPMENT_PLAN.md                🔒 module-by-module build plan
├── backups/                           🔒 local pg_dump backups of the database
├── docs/
│   ├── architecture/                  🔒 architecture PDF
│   ├── IMPLEMENTATION_PLAN.md         🔒 phases, corrected flow, HITL points
│   ├── PLAGIARISM_CHECKER_PLAN.md     🔒 similarity-service status & plan
│   ├── ENGINEERING_GUIDELINES.md      🔒 LLD rules every module follows
│   ├── adr/                           🔒 architecture decision records
│   └── runbook.md                     🚧 Phase 9 — operations guide (pushed)
│
├── libs/contracts/                    🚧 Phase 1/2 — versioned shared schemas: service DTOs + MessageBus commands/events
│
├── backend/                           ✅ from FormatingAgent/backend (with git history) — core API + workflow
│   ├── pyproject.toml  uv.lock        ✅ dependencies, locked (requirements.txt is generated from uv.lock for Docker)
│   ├── alembic.ini  alembic/          ✅ database migrations (0001_baseline = the original schema · 0002_workflow · 0003_requirements · 0004_review_reports)
│   ├── app/
│   │   ├── main.py config.py container.py        ✅
│   │   ├── api/routers/               ✅ incl. workflow.py (runs, decisions, ledger), requirements.py (guidelines), reviews.py (council reports) (+ auth, reports 🚧)
│   │   ├── agent/                     ✅ Formatting Agent (LangGraph) — run by the workflow's formatting stage
│   │   ├── documents/ formatting/ journals/ versions/ storage/ llm/ services/   ✅
│   │   ├── validation/                ✅ formatting checks + ledger.py (which check family passed for which version)
│   │   ├── db/                        ✅ repository port + memory impl; sql/ = SQLAlchemy tables, repository,
│   │   │                                 schema-version check; migrate.py = `python -m app.db.migrate`
│   │   ├── auth/                      🚧 Phase 0 — users, tokens, owner checks
│   │   ├── workflow/                  ✅ Phase 2 — graph.py, state.py, stages/ (registry in factory.py)
│   │   │                              ✅ Phase 7 — impact.py (what changed → which checks re-run) +
│   │   │                                 final validation that never carries a pass over an edit
│   │   ├── messaging/                 🚧 Phase 2 — MessageBus port + in-process adapter (RabbitMQ adapter later)
│   │   ├── decisions/                 ✅ Phase 2 — generic human-in-the-loop decisions + audit trail
│   │   ├── context/  knowledge/       🚧 Phase 2 — context builder, chunking + pgvector retrieval
│   │   ├── requirements/              ✅ Phase 3 — settings.py (rule allow-list), parser.py (LLM + grounding),
│   │   │                                 sources.py (URL/PDF), conflicts.py (rule × rule, rule × paper)
│   │   ├── review/                    ✅ Phase 4 — LLM Council: rubric.py (anchored 1–5 criteria), council.py
│   │   │                                 (independent → anonymised cross-review → synthesis), context.py, factory.py
│   │   ├── revision/                  ✅ Phase 5 — Revision Agent: planner.py (issues → ≤N targeted edits),
│   │   │                                 reviser.py (drafts once, plagiarism rewrite/cite), apply.py (places
│   │   │                                 accepted edits exactly), citations.py (title → Semantic Scholar)
│   │   ├── humanisation/              ✅ Phase 6 — opt-in readability pass: protect.py (de-tex/re-tex,
│   │   │                                 locked tokens), checks.py (numbers, length, reading ease),
│   │   │                                 meaning.py (embeddings), humaniser.py (≤2 attempts per paragraph)
│   │   ├── similarity/                ✅ Phase 2 — SimilarityEngine port (similarity-service client adapter 🚧 Phase 1)
│   │   └── observability/             🚧 Phase 0 — structured logs, LLM tracing, cost
│   ├── evals/                         ✅ Phase 4 — council_variance.py (score stability over repeated runs)
│   │                                  ✅ Phase 5 — revision_effect.py (issues fixed vs new, score before/after)
│   │                                  ✅ Phase 6 — humanisation_quality.py (token/number preservation, meaning, readability)
│   └── tests/                         ✅ mirrors app/
│
├── similarity-service/                ✅ from PlagiarismChecker — refactored in Phase 1
│   └── backend/                       ✅ FastAPI + Celery + SPECTER2 novelty engine; one image runs as API and worker
│   # Phase 1 target: app/{api,segment,sources,fulltext,lexical,semantic,novelty}, tests/
│
├── latex-compiler/                    ✅ from FormatingAgent — TeX Live + pandoc service (Python 3.11, Docker only)
│
├── frontend/                          ✅ from FormatingAgent/frontend (with git history) — the application's only UI
│   ├── src/features/                  ✅ sessions, chat, document, journals, workspace, workflow (timeline, decisions, council report)
│   │   └── similarity/ review/ revision/ versions/   🚧 Phase 8
│   └── e2e/                           🚧 Phase 8 — Playwright
│
├── third_party/
│   └── paper-orchestra/               ✅ selected Google Research PaperOrchestra components (Apache-2.0),
│                                         staged here until each is adapted into backend/ (see its README)
│
├── evals/                             🚧 Phase 1/4/5 — datasets (papers, seeded plagiarism), runners, results
└── infra/                             🚧 Phase 9 — production compose, reverse proxy, backups (RabbitMQ when services split)
```

### Where each part came from

| Source | Destination | How |
|---|---|---|
| `FormatingAgent/backend` (8 commits) | `backend/` | `git subtree add` — history preserved; its uncommitted work carried over in a separate commit |
| `FormatingAgent/frontend` | `frontend/` | `git subtree add` — history preserved; uncommitted work carried over separately |
| `FormatingAgent` root (`fef792d`) | `latex-compiler/`, `docker-compose.yml`, `.env.example` | copied from that commit |
| `PlagiarismChecker` (no git history) | `similarity-service/` | original code first, then the M0 fixes and tests as separate commits; its standalone UI was later removed (single UI) |
| `paper-orchestra` (`d9bae99`) | `third_party/paper-orchestra/` | selected files only — see its README |
| broken `Sankalan/.git` (one orphaned commit) | tag `archive/prototype-2026-07-26` | kept for reference |

---

## Run — one command

```bash
cp .env.example .env                                                        # Postgres/MinIO secrets, host ports
cp backend/.env.example backend/.env                                        # LLM API key
cp similarity-service/backend/.env.example similarity-service/backend/.env  # Groq + Semantic Scholar keys
docker compose up -d        # or: make dev
```

That single command pulls every missing image, builds every missing one (exact versions from
`uv.lock`, base images pinned by digest) and starts the whole application:

| Service | Host URL / port | What |
|---|---|---|
| `frontend` | http://localhost:3000 | the UI |
| `backend` | http://localhost:8000/docs | core API + Formatting Agent |
| `similarity-api`, `similarity-worker` | http://localhost:8100/docs | novelty / plagiarism analysis (API + Celery worker, one image) |
| `latex-compiler` | http://localhost:8080 | TeX Live + pandoc |
| `postgres` · `minio` · `redis` | 5432 · 9000 (console 9001) · 6379 | data · files · similarity task queue |

Host ports bind to `127.0.0.1` and can be changed in `.env`. After pulling new code, `make build`
rebuilds the application images (the 4.5 GB `latex-compiler` image is rebuilt only on purpose:
`docker compose build latex-compiler`). The compose project name stays `formatingagent`, so the
existing Postgres/MinIO volumes are reused. `make down` stops everything.

### Environment variables

Every component has a committed `.env.example` listing **all** variables it reads. Copy it to
the git-ignored file in the second column and fill in the secrets.

| Template | Copy to | Needed for | Must fill in |
|---|---|---|---|
| [`.env.example`](.env.example) | `.env` | docker compose (Postgres, MinIO, host ports) | `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` (change ports if 3000/5432 are taken) |
| [`backend/.env.example`](backend/.env.example) | `backend/.env` | core API (required by compose) | the key of the active LLM provider (default Groq: `GROQ_API_KEY`); `DATABASE_URL` / `MINIO_*` only when running on the host |
| [`similarity-service/backend/.env.example`](similarity-service/backend/.env.example) | `similarity-service/backend/.env` | similarity API + worker (required by compose) | `GROQ_API_KEY`; `SEMANTIC_SCHOLAR_API_KEY` recommended |
| [`frontend/.env.example`](frontend/.env.example) | `frontend/.env.local` | UI dev server on the host | nothing (defaults to `http://127.0.0.1:8000`) |
| [`latex-compiler/.env.example`](latex-compiler/.env.example) | `latex-compiler/.env` | compiler container (optional) | nothing |

Semantic Scholar pacing (`similarity-service`): `SEMANTIC_SCHOLAR_REQUEST_DELAY_SECONDS`
(default `1.1` — minimum gap between any two requests; a key allows 1 request/second),
`SEMANTIC_SCHOLAR_MAX_RETRIES` and `SEMANTIC_SCHOLAR_RETRY_BACKOFF_SECONDS` (HTTP 429 handling).

Backend application settings live in `backend/app/config.py`; override any of them per
environment with `GROUP__FIELD` (e.g. `LLM__PROVIDER=openai`). Test-only variables
(`TEST_DATABASE_URL`, `TEST_MINIO_*`, `LATEX_SERVICE_URL`, `RUN_MODEL_TESTS`) are set by
`make test-integration` or in the shell.

### Develop on the host

Tooling: [uv](https://docs.astral.sh/uv/), Node 24 (`.nvmrc`), Docker, GNU make
(Windows: `winget install ezwinports.make`).

```bash
make install                                         # venvs (Python 3.13) + node_modules, from the lock files
docker compose up -d postgres minio latex-compiler   # infrastructure only
uv --directory backend run python -m uvicorn app.main:app --reload --loop asyncio:SelectorEventLoop
npm --prefix frontend run dev
```

Use `127.0.0.1`, not `localhost`, for service URLs: compose publishes on IPv4 loopback only, and
browsers may try HTTPS on host names. On Windows the PostgreSQL checkpointer needs the selector
event loop shown above. Dependencies change through `pyproject.toml` + `make lock`, never by
editing `requirements.txt` (it is generated).

> **Windows with Smart App Control:** use a python.org / Microsoft Store Python 3.13 (uv-managed
> Python builds are blocked), run tools as `python -m …` (the make targets do), and run the
> torch-based similarity code in Docker. A newly downloaded DLL can be blocked once on its first
> load — rerun.

### Where data lives

| Data | Store |
|---|---|
| Every file: original uploads (V1), each version's `.tex`, PDF, structured content, validation report | **MinIO** — buckets `papers` and `outputs`, key `sessions/{id}/v{n}/…` (private; served only through the API) |
| Sessions, chat messages, version metadata | **PostgreSQL** |
| Agent runs paused for the user's answers | **PostgreSQL** (LangGraph checkpointer) — survive restarts |
| SPECTER2 model weights | Docker volume `hf_cache` (downloaded once by the similarity worker) |
| Database schema version | **PostgreSQL** table `alembic_version` (managed by Alembic) |

### Database migrations

The schema is owned by Alembic (`backend/alembic/`); the backend never creates tables.

| Command | What it does |
|---|---|
| `make dev` | the one-shot `migrate` service brings the database to the latest schema, then the backend starts |
| `make migrate` | the same on demand |
| `make migration name="add users"` | change a table model in `backend/app/db/sql/tables.py`, then generate the migration from it (review the file before committing) |
| `make db-check` | fails if the table models and the migrations disagree (also run in CI) |

The backend refuses to start if the database is not at the revision the code expects. A
database created before migrations existed is recognised and recorded as the baseline (`0001`)
without changing its data. Back up first: `docker compose exec -T postgres sh -c 'pg_dump -U
"$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/db.dump'` then `docker compose cp postgres:/tmp/db.dump backups/`.

**Rotating credentials:** Postgres reads `POSTGRES_PASSWORD` only when its volume is first
created. To change it later run
`docker compose exec postgres psql -U <user> -c "ALTER USER <user> PASSWORD '<new>'"`, then update
`.env` (and `backend/.env`). MinIO reads its root credentials from `.env` on every start.

## Tests

```bash
make test              # unit tests of every Python service — no services needed
make lint typecheck    # ruff (shared ruff.toml) + eslint + TypeScript
make test-integration  # migrates, then backend tests against the running stack (make dev first); credentials from .env
make db-check          # table models vs migrations
```

### Continuous integration

| Workflow | Runs on | Jobs |
|---|---|---|
| `ci.yml` | every push to `master`, every pull request | lint & type check · unit tests (backend, similarity-service) · integration tests against Postgres + MinIO · Docker build of backend, frontend, similarity images |
| `compiler.yml` | changes to the compiler or the code that drives it, weekly, on demand | build the TeX Live image · compiler integration tests |

CI uses the same `make` targets and lock files as local development; actions are pinned to
commit SHAs.

The real SPECTER2 check is opt-in: `RUN_MODEL_TESTS=1` with `SEMANTIC_SCHOLAR_API_KEY` set
(on Windows, run it in Docker).

The pre-migration codebases are kept locally in `old repos/` (git-ignored, not part of the repo).

---

## Conventions

**Commits** follow [Conventional Commits](https://www.conventionalcommits.org/):
`type(scope): summary`, where `type` ∈ `feat fix test docs chore refactor build ci` and
`scope` is the top-level folder (`backend`, `frontend`, `similarity-service`, `latex-compiler`,
`third-party`, `docs`, `repo`). One logical change per commit; the body says *why* and lists
what changed. This log is the project's progress record.

**Code structure & design:** bounded contexts with ports & adapters, imports only through a
context's public `__init__.py`, one composition root (`container.py`), extend by registration,
versioned contracts for anything crossing a boundary, idempotent message handlers, no hard-coded
config, pinned dependencies.

**Structure changes:** any commit that adds, moves or removes a top-level or `app/` folder also
updates the tree above (status marker included).

**Secrets** never go in the repo: `.env` files are git-ignored; only `.env.example` templates
are committed.
