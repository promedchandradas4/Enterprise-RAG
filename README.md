# 01 · Enterprise Knowledge-Base RAG

> Ask questions about a company's documents and get accurate, **cited** answers, while
> **role-based access control** makes sure each person only sees what they're allowed to.

Built on the week-5 Insurellm RAG from `llm_engineering` (`pro_implementation` + `evaluation`),
then extended with the features a real company would need: multi-format ingestion, incremental
indexing, hybrid search, citations, access control, a REST API, tests and Docker.

> 📓 **Learn the code:** open [`project_guide.ipynb`](project_guide.ipynb) in this folder. Its read-only source views display the current project files alongside explanations and runnable examples, without exporting duplicate code.

---

## Table of contents
1. [Features](#features)
2. [Architecture](#architecture)
3. [Project structure](#project-structure)
4. [Prerequisites](#prerequisites)
5. [Setup](#setup)
6. [Usage](#usage) — UI · API · ingestion
7. [Access control](#access-control)
8. [Configuration](#configuration)
9. [Evaluation](#evaluation)
10. [Testing](#testing)
11. [Docker](#docker)
12. [Troubleshooting](#troubleshooting)
13. [Roadmap](#roadmap)
14. [Maintenance and security review](#maintenance-and-security-review)

---

## Features

| Feature | Details | Code |
|---|---|---|
| Multi-format loading | Markdown, TXT, **PDF**, **DOCX**; a broken file is skipped and logged, never fatal | `rag/loaders.py` |
| **Incremental indexing** | SHA-256 per file: only new/changed files are re-embedded; deleted files are removed from the index | `rag/ingest.py` |
| Two chunking modes | `semantic`: heading-aware, with overlap, every chunk prefixed with `[Document > Section]` (free) · `llm`: week-5 style, headline + summary per chunk | `rag/chunking.py` |
| **Hybrid search** | Vector search (Chroma, cosine) + keyword search (BM25), merged with Reciprocal Rank Fusion | `rag/store.py` |
| Query rewriting | Turns follow-ups like "what about his salary?" into a standalone search query | `rag/retriever.py` |
| LLM reranking | Reorders candidates by relevance; falls back to the fused order if it fails | `rag/retriever.py` |
| **Cited answers** | Every fact cited as `[1]`, `[1, 3]` or `[2-4]`; only citations that point to real sources are returned; images are stripped from answers | `rag/answer.py` |
| **Role-based access** | Levels: public → internal → confidential → restricted. Filtered *inside* the search, so restricted text never reaches the LLM. Unknown roles, unmapped folders and chunks without a level all fail closed. | `rag/access.py` |
| REST API | FastAPI, API key → role (constant-time check), validated chat history, per-key rate limit, request IDs, admin-only ingestion; refuses to run without keys unless `DEV_MODE=true` | `api/main.py` |
| Chat UI | Gradio, login-bound roles (`UI_USERS`), example questions, loading / empty / error states, colour-coded sources with cited chunks highlighted, responsive layout | `app.py`, `ui_theme.py` |
| Evaluation | MRR, nDCG, keyword coverage, LLM-as-a-judge (accuracy, completeness, relevance) on 150 questions | `evaluation/eval.py` |
| Any provider | OpenAI, Groq, Ollama, OpenRouter, Azure: anything OpenAI-compatible | `rag/llm.py` |
| Resilience | Retries with exponential backoff on transient errors only (rate limits, timeouts, 5xx), 60 s request timeout; ingestion embeds before it touches the index, so a failed run never leaves a document half-indexed | `rag/llm.py`, `rag/ingest.py` |

## Architecture

```
                 ┌────────────── INGESTION (python -m rag.ingest) ───────────────┐
 data/knowledge-base/   load (md/pdf/docx)  →  hash check  →  chunk  →  embed  →  Chroma + BM25
   company/   public                          (skip unchanged)                    (access_level on
   products/  public                                                               every chunk)
   contracts/ confidential
   employees/ restricted
                 └────────────────────────────────────────────────────────────────┘

                 ┌──────────────────────── QUERY ────────────────────────────────┐
 question + role → rewrite query → vector search ┐                                 
                                  keyword search ┼→ RRF fusion → LLM rerank → top-k
                   (both filtered by role)       ┘                              │
                                                     answer with [n] citations ←┘
                 └────────────────────────────────────────────────────────────────┘
```

## Project structure

```
01_enterprise_rag/
├── rag/                    # the engine (importable package)
│   ├── config.py           # all settings, read from .env
│   ├── access.py           # roles, access levels, search filters
│   ├── loaders.py          # md / txt / pdf / docx loading + file hashing
│   ├── chunking.py         # semantic and LLM chunking
│   ├── llm.py              # chat, structured JSON output, embeddings, retries
│   ├── store.py            # Chroma + BM25 + Reciprocal Rank Fusion
│   ├── ingest.py           # incremental ingestion CLI
│   ├── retriever.py        # rewrite → hybrid search → rerank
│   ├── answer.py           # RAGEngine: answers with citations
│   ├── logging_conf.py     # logging setup
│   └── models.py           # Pydantic data models
├── api/main.py             # FastAPI service
├── app.py                  # Gradio chat UI
├── ui_theme.py             # Gradio theme and CSS
├── evaluation/
│   ├── eval.py             # retrieval + answer evaluation
│   └── tests.jsonl         # 150 test questions with reference answers
├── tests/                  # offline pytest suite (no API key needed)
│   └── test_audit_fixes.py # regression tests for the security and reliability fixes
├── data/knowledge-base/    # demo documents (Insurellm)
├── storage/                # vector index (created on first ingest, git-ignored)
├── landing/                # static marketing site for Netlify (separate; see landing/README.md)
├── project_guide.ipynb     # explanations and read-only views of the canonical source
├── pyproject.toml          # single editable runtime + development dependency list
├── uv.lock                 # exact, tested versions (uv sync)
├── requirements.lock       # the same versions for pip/Docker, exported from uv.lock
├── .env.example            # public template; .env holds private local settings
├── Dockerfile  .dockerignore  docker-compose.yml
```

## Prerequisites
- Python **3.11–3.13** (3.12 recommended)
- [`uv`](https://docs.astral.sh/uv/) (or plain `pip`)
- An OpenAI API key, or a key for any OpenAI-compatible provider

## Setup

```powershell
cd 01_enterprise_rag
uv sync                       # creates .venv with the exact versions in uv.lock (incl. pytest)
.venv\Scripts\activate        # (macOS/Linux: source .venv/bin/activate) or prefix commands with `uv run`
Copy-Item .env.example .env   # first setup only; keep an existing .env
# open .env and set OPENAI_API_KEY, API_KEYS and UI_USERS
# for local testing without logins only, set DEV_MODE=true
python -m rag.ingest          # build the index (about a minute for the demo data)
```

Without `uv sync`: `python -m pip install --require-hashes -r requirements.lock` installs the same
runtime versions into an activated virtual environment. Use `uv sync` to include the locked test tools.

**Dependencies:** edit only `pyproject.toml`. `uv.lock` pins the resolved versions; `requirements.lock`
is a generated runtime export with integrity hashes for pip and Docker. Refresh and verify with:

```powershell
uv lock --upgrade
uv sync --locked
uv export --frozen --no-dev --no-emit-project --no-annotate -o requirements.lock
uv run --locked pytest -q
uv audit --locked
```

## Usage

### Chat UI
```powershell
python app.py
```
Sign in, ask a question (or click an example) and see the sources, with access-level badges, on the right.
Your role comes from your login, set in `UI_USERS`:

```ini
UI_USERS={"alice": {"password": "change-me", "role": "hr"}, "sam": {"password": "change-me", "role": "employee"}}
```

With `DEV_MODE=true` and no `UI_USERS`, the UI skips the login and shows a role picker instead, so you
can try *"What is Alex Chen's salary?"* as `guest` and then as `hr`. This mode binds the UI to loopback;
anyone with local access can read every role's documents. For production, configure logins and put
SSO and HTTPS in front of the app.

### REST API
```powershell
uvicorn api.main:app --reload --port 8000
```
Interactive docs: http://localhost:8000/docs

```powershell
# dev mode (DEV_MODE=true and API_KEYS empty): role comes from the request body
Invoke-RestMethod -Method Post http://localhost:8000/query -ContentType "application/json" `
  -Body '{"question": "Who founded Insurellm?", "role": "employee"}'

# production mode (API_KEYS set): role comes from the key
Invoke-RestMethod -Method Post http://localhost:8000/query -Headers @{"X-API-Key"="change-me-staff-key"} `
  -ContentType "application/json" -Body '{"question": "Which products do we sell?"}'
```

| Endpoint | Method | Who | What |
|---|---|---|---|
| `/health` | GET | anyone | status and version |
| `/query` | POST | any valid key | `{question, history?}` → `{answer, citations, chunks, rewritten_query}`. `history` = up to 20 `{role: "user" \| "assistant", content}` turns |
| `/ingest?rebuild=false` | POST | admin | run incremental (or full) ingestion |

Errors: `400` unknown `role` (dev mode) · `401` bad or missing key · `403` not an admin (`/ingest`) ·
`409` ingestion already running · `422` invalid body (for example a `system` turn in `history`) ·
`429` rate limit (`RATE_LIMIT_PER_MIN`, see `Retry-After`) · `500` knowledge-base folder or `FOLDER_ACCESS`
invalid (`/ingest`) · `502` the LLM provider failed · `503` `API_KEYS` not set and `DEV_MODE` off.

### Ingestion
```powershell
python -m rag.ingest            # incremental: only new/changed/deleted files
python -m rag.ingest --rebuild  # wipe and rebuild (needed after changing EMBEDDING_MODEL)
```

Stop `app.py` and the API before running the command: a running process keeps its own handle on the
index and only sees the new data after a restart. While the API runs, use `POST /ingest` instead.

**Use your own documents:** put them in `data/knowledge-base/<folder>/`, set the folder's level in
`FOLDER_ACCESS` and `COMPANY_NAME` in `.env`, then run `python -m rag.ingest`.

Run ingestion after changing `FOLDER_ACCESS` or `DEFAULT_ACCESS` too. It refreshes permissions on
unchanged indexed documents without re-embedding their text. Restart other index readers afterward.

## Access control

| Folder | Level | guest | employee | manager | hr / admin |
|---|---|:-:|:-:|:-:|:-:|
| `company/`, `products/` | public | ✅ | ✅ | ✅ | ✅ |
| *(any other folder)* | restricted (`DEFAULT_ACCESS`) | ❌ | ❌ | ❌ | ✅ |
| `contracts/` | confidential | ❌ | ❌ | ✅ | ✅ |
| `employees/` | restricted | ❌ | ❌ | ❌ | ✅ |

## Configuration

All settings live in `.env`; copy the public `.env.example` template on first setup.

| Variable | Default | Meaning |
|---|---|---|
| `OPENAI_API_KEY` | — | Your key |
| `LLM_BASE_URL` | OpenAI | Any OpenAI-compatible endpoint (Groq, Ollama `http://localhost:11434/v1`, …) |
| `LLM_MODEL` / `FAST_MODEL` | `gpt-4.1-mini` / `gpt-4.1-nano` | Answer model / rewrite + rerank + chunking model. `gpt-4.1-nano` is retired, so it is replaced by `LLM_MODEL`; any other missing `FAST_MODEL` logs a warning and falls back to `LLM_MODEL` |
| `EMBEDDING_MODEL` | `text-embedding-3-large` | Embedding model (re-ingest with `--rebuild` after changing it) |
| `EMBEDDING_PROVIDER` / `EMBEDDING_BASE_URL` | `openai` / `LLM_BASE_URL` | `hash` = offline demo embedder (no key, low quality) / a separate embeddings endpoint |
| `KB_PATH` / `INGEST_WORKERS` | `data/knowledge-base` / `3` | Documents folder / parallel calls in `llm` chunking mode |
| `CHUNKING_MODE` | `semantic` | `semantic` or `llm` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1200` / `250` | Characters |
| `ENABLE_HYBRID` / `ENABLE_QUERY_REWRITE` / `ENABLE_RERANK` | `true` | Switch each retrieval stage on or off |
| `RETRIEVAL_K` / `FINAL_K` | `20` / `8` | Candidates fetched / chunks sent to the LLM |
| `RERANK_CANDIDATES` / `RERANK_CHARS` | `12` / `800` | Chunks the LLM reranks / characters of each it sees |
| `FOLDER_ACCESS` | see above | JSON: folder → access level |
| `DEFAULT_ACCESS` | `restricted` | Level for folders not listed in `FOLDER_ACCESS` |
| `API_KEYS` | `{}` | JSON: API key → role. Empty = the API refuses requests unless `DEV_MODE=true` |
| `UI_USERS` | `{}` | JSON: username → `{password, role}` for the chat UI login |
| `DEV_MODE` | `false` | Local testing only: trust a client-chosen role (UI picker, API body) |
| `RATE_LIMIT_PER_MIN` | `30` | API requests per minute per key (per IP in dev mode); `0` = off |
| `COMPANY_NAME` | `Insurellm` | Used in prompts and the UI |
| `LOG_LEVEL` | `INFO` | Logging level |

## Evaluation

```powershell
python -m evaluation.eval --retrieval-only               # cheap: retrieval metrics on all 150 questions
python -m evaluation.eval --limit 30 --out results.json  # + LLM-judged answer quality
```

Results are reported overall and per category (direct fact, temporal, spanning, comparative,
numerical, relationship, holistic). Use them to compare settings: `CHUNKING_MODE=llm`, hybrid on/off,
rerank on/off, different `FINAL_K`.

## Testing

```powershell
uv run --locked pytest -q
```
The tests run offline: they use a deterministic hashing embedder and stub the LLM. They cover access
levels, chunking, incremental ingestion (add / change / delete), access filtering in both searches,
rank fusion, citations, API authentication and roles, and (in `tests/test_audit_fixes.py`) the
security and reliability fixes: fail-closed access, history validation, ingest atomicity, the BM25
race, rate limiting, citation formats and image stripping. Review regressions also cover permission
changes, malformed access metadata, UI authentication and callback validation, and evaluation metrics.
The static landing site's checks run with `npm test --prefix landing`.

## Docker

```powershell
docker build -t enterprise-rag .
# 1) build or update the index (repeat whenever documents change)
docker run --rm --env-file .env -e DEV_MODE=false -v ${PWD}/storage:/app/storage enterprise-rag python -m rag.ingest
# 2) serve the API (runs as a non-root user; set API_KEYS in .env first)
docker run -p 8000:8000 --env-file .env -e DEV_MODE=false -v ${PWD}/storage:/app/storage enterprise-rag
```

`-e DEV_MODE=false` overrides the local `.env`: a container must never trust client-chosen roles.

With Docker Compose (named volume, `DEV_MODE` forced off for both services; set `API_KEYS` and
`UI_USERS` in `.env` first):

```powershell
docker compose run --rm rag-api python -m rag.ingest
docker compose up -d
```

## Troubleshooting

| Problem | Fix |
|---|---|
| `Knowledge base folder not found` | Check `KB_PATH` or that `data/knowledge-base` exists |
| `Missing credentials` (or `The api_key client option must be set`) | Put `OPENAI_API_KEY` in `.env` (in this folder) |
| Dimension mismatch error from Chroma | You changed the embedding model: `python -m rag.ingest --rebuild` |
| Rate-limit errors with `CHUNKING_MODE=llm` | Set `INGEST_WORKERS=1` |
| Log says `Model '...' was not found` | OpenAI retired that model. Set `FAST_MODEL` / `LLM_MODEL` in `.env` to a current one (see the provider's deprecations page); `gpt-4.1-mini` retires on 14 Jan 2027 |
| Answers say "I don't know" | Check your role can see the documents; try `admin`; run the evaluation |
| API returns `503 API_KEYS is not configured` | Set `API_KEYS`, or `DEV_MODE=true` for local testing |
| `python app.py` exits with `Set UI_USERS in .env` | Add `UI_USERS`, or `DEV_MODE=true` for local testing |
| Docker: `Permission denied` writing `storage/` | `storage/` on the host must be writable by UID 10001 |
| Docker: `attempt to write a readonly database` | Volume created by an older root image: `docker compose run --rm -u 0 rag-api chown -R 10001:10001 /app/storage` |

## Roadmap
- Managed vector DB (pgvector, Qdrant) behind `KnowledgeStore`
- SSO/JWT and per-document ACLs instead of per-folder levels
- Tracing (LangSmith / OpenTelemetry) and a semantic answer cache

## Maintenance and security review

The canonical Python source is in `rag/`, `api/`, `app.py`, `ui_theme.py`, `evaluation/` and `tests/`.
The static site is maintained in `landing/src/`; `landing/dist/` is its generated deployment output.
The stale `_notebook_export/` and duplicate `final/` trees were removed. Nginx is not used.
The notebook reads these files directly and cannot regenerate stale project copies.

The 2026-11-23 review preserved the retrieval pipeline, prompts, data and existing index. It fixed
blank API-key authentication, unrestricted Docker UI configuration, stale indexed permissions,
invalid access metadata, landing-server path traversal and callback input validation. The source
recovery archive is `.cleanup-backup-20261123.zip`; it is excluded from Git and container builds.

Dependency definitions now use the current compatible versions, with `charset-normalizer` updated
from 3.5.2 to 3.5.3. Dependency exports include hashes. Re-run the commands in Setup after edits.

**Outstanding dependency advisories:** `uv audit --locked` checked 115 packages and returned eight
records representing four unique ChromaDB 1.5.9 advisories. No fixed versions were reported:

- [CVE-2026-45829](https://github.com/advisories/GHSA-f4j7-r4q5-qw2c): server model-loading code injection.
- [CVE-2026-45830](https://github.com/advisories/GHSA-2wm9-hf6c-p5cr): missing server tenant authorization.
- [CVE-2026-45831](https://github.com/advisories/GHSA-xph7-9rjv-w5fr): server RBAC resource-scope checks.
- [CVE-2026-45833](https://github.com/advisories/GHSA-36p7-vc44-83pf): server collection-update code injection.

This application uses an embedded `PersistentClient`, provides its own embeddings, and exposes no
Chroma server or remote model-loading configuration. Based on that code review, the described
server entry points are not reachable through this application's API. Keep the database embedded
and its files private; reassess these advisories before introducing a Chroma server. The scanner
findings remain visible and are not suppressed. The review is not a certification of security.

Verification completed on 2026-11-23: 86 Python tests and all four landing-server tests passed;
the landing build and Docker Compose configuration validation passed. All 111 installed Python
packages passed dependency compatibility checks. Notebook code cells parse and all 30 source views
point to existing files. A source scan found no matching hardcoded credential patterns or remaining
identical nonempty source/data files (generated output, caches and the recovery archive excluded).
Docker image builds and container startup remain unverified because the Docker Desktop Linux engine
was not running. Live provider calls were not made; the Python suite uses offline embeddings and stubs.

## Environment template

Copy [`.env.example`](.env.example) to `.env` once, then supply your own provider credentials,
API keys and UI logins. The template defaults to `DEV_MODE=false`. Keep `.env` private and enable
development mode only for local testing.
