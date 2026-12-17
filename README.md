# Enterprise RAG

A production-ready **retrieval-augmented generation (RAG)** web app: upload your company's documents, then ask questions in a chat and get answers that cite the exact document and page they came from.

It runs **fully local and free** with [Ollama](https://ollama.com) (default model `qwen3:8b`), or in the cloud with any **OpenAI-compatible API** (OpenAI, Groq, OpenRouter, ...).

> **Screenshots:** _add yours here_ — `docs/screenshots/chat.png`, `documents.png`, `admin.png`

---

## Features

**Retrieval quality**
- **Hybrid search**: semantic vector search (ChromaDB) **+** BM25 keyword search, merged with **Reciprocal Rank Fusion**
- **Reranking** of the fused candidates (built-in embedding reranker, or an optional cross-encoder)
- **History-aware query rewriting**: follow-ups like "and what about their revenue?" become standalone search queries
- **Cited answers**: inline `[1]`, `[2]` markers that open the source passage (document, page, section, snippet)
- **Evaluation** (LLM-as-judge): faithfulness, answer relevancy, context precision and context recall for each answer
- **Self-correction**: if faithfulness is below the threshold, the answer is regenerated with a stricter prompt

**Enterprise features**
- JWT authentication with **roles**: `admin` (shared library, users, traces) and `user` (own private workspace + chat)
- First admin created automatically from env; optional self-registration (off for invite-only companies)
- **Rate limiting** per user / IP, separate chat limit (shared across instances when Redis is configured)
- Upload validation: PDF / TXT / Markdown / DOCX, size limit, file-signature check, **SHA-256 duplicate detection**
- **Background ingestion** with live status (`uploaded → parsing → chunking → indexing → indexed / failed`), auto-resume after restart; optional **Redis queue + worker** so indexing never blocks the API
- Per-user **conversation history** with **thumbs up/down feedback** on answers (satisfaction % in admin stats)
- **Per-user workspaces**: every user uploads into a private workspace only they (and admins) can search; admin uploads form the shared company library. Duplicate detection is scoped per workspace
- **Document-level access control** (shared library): each shared document is `all`, `admin_only`, or `restricted` to named users — enforced in retrieval, not just the UI
- **Audit log**: login, upload, delete, reindex, visibility and role changes, feedback
- **Knowledge gaps**: admin report grouping unanswered / low-quality questions so missing documents are obvious
- **Admin dashboard**: traces with retrieval-pipeline stages (vector/BM25/fusion/rerank scores + latencies), evaluation scores, usage stats, user management
- **Structured JSON logs** with request IDs (`X-Request-ID`), `/health` (liveness) and `/ready` (readiness) probes
- Secure defaults: CORS allow-list from env, security headers, refuses to start in production with a weak `SECRET_KEY`
- SQLite by default, **PostgreSQL** via `DATABASE_URL`; optional **Redis** (queue, shared rate limits, embedding cache) via `REDIS_URL`
- **Streaming** answers over Server-Sent Events

**Frontend**: React + TypeScript + Vite + Tailwind. Login, streaming chat with clickable citations, document library with drag-and-drop upload, admin dashboard, light/dark mode.

---

## Architecture

```mermaid
flowchart LR
    U[Browser<br/>React SPA] -- JWT / SSE --> API[FastAPI]
    subgraph Backend
        API --> AUTH[Auth & roles<br/>rate limits]
        API --> ING[Ingestion worker<br/>parse → chunk → embed]
        API --> RAG[RAG pipeline]
        RAG --> RW[Query rewrite<br/>with chat history]
        RW --> HS{Hybrid search}
        HS --> VS[(ChromaDB<br/>vectors)]
        HS --> BM[BM25<br/>keyword index]
        VS --> RRF[Reciprocal<br/>Rank Fusion]
        BM --> RRF
        RRF --> RR[Reranker]
        RR --> GEN[LLM answer<br/>with citations]
        GEN --> EV[Evaluator +<br/>self-correction]
    end
    ING --> VS
    ING --> DB[(SQLite / Postgres<br/>users, docs, chunks,<br/>chats, traces)]
    EV --> DB
    GEN <--> LLM[[Ollama qwen3:8b<br/>or OpenAI-compatible API]]
    ING -. optional .-> REDIS[(Redis<br/>queue · rate limits<br/>embedding cache)]
    AUTH -. optional .-> REDIS
```

```
backend/app/
  main.py            app setup, middleware, error handlers, serves the built frontend
  config.py          all settings (pydantic-settings, read from .env)
  models.py          User, Document, Chunk, Conversation, Message, Trace, TraceChunk
  api/               auth, documents, chat (SSE), admin, health
  services/          parsing, chunking, embeddings, llm, vector_store, keyword_search,
                     fusion (RRF), rerank, retrieval, rag, evaluation, ingestion
backend/tests/       pytest suite (fake LLM + fake embeddings, no network needed)
frontend/            React app (Vite)
scripts/seed.py      upload a folder of documents through the API
sample_docs/         demo data (public "Attention Is All You Need" paper + company articles), safe to delete
```

---

## Quick start (local, Windows)

You need **Python 3.10+**, **Node.js 20+** and **Ollama**.

### Easiest: one command

From the project folder in PowerShell:

```powershell
python start.py
```

First run sets up the venv and dependencies, copies `.env.example` to `.env` and pauses so you can set `ADMIN_EMAIL`, `ADMIN_PASSWORD` and `SECRET_KEY`, checks Ollama/`qwen3:8b`, then starts the backend and frontend and opens the app. If `REDIS_URL` is set in `.env`, it also starts the ingestion worker (`python -m backend.app.worker`) in its own window — required, or uploads would stay at `uploaded` in the Redis queue. Use `python start.py --check` to only verify Python/Node/Ollama/`.env` without starting anything.

The manual steps below do the same thing window by window.

### 1. Pick your model

```powershell
ollama list
```

Copy the exact model name into `OLLAMA_MODEL` in `.env` (next step). Recommended: `qwen3:8b` (best answers). `qwen2.5:7b` also works well; `qwen3.5:4b` is a lighter, faster option. If you don't have one yet: `ollama pull qwen3:8b`.

Qwen3-style "thinking" output is turned off automatically (`think: false`) and any `<think>` text is stripped, so answers come back clean.

### 2. Backend

From the project folder in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r backend\requirements-dev.txt
copy .env.example .env                # then edit .env: ADMIN_EMAIL, ADMIN_PASSWORD, OLLAMA_MODEL
uvicorn backend.app.main:app --reload --port 8000
```

Check it: open http://localhost:8000/ready — every check should say `"ok": true`. If the LLM check says the model is not pulled, fix `OLLAMA_MODEL` or run the `ollama pull` command it shows. The first start downloads the small embedding model (~80 MB) once.

API docs (Swagger): http://localhost:8000/api/docs

### 3. Frontend (second PowerShell window)

Open a **second** PowerShell window (leave the backend running in the first), go to the unzipped `enterprise-rag` folder, then:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and sign in with the `ADMIN_EMAIL` / `ADMIN_PASSWORD` from `.env`.

### 4. Load the sample documents (optional)

With the backend still running in the first window, open a **third** PowerShell window, go to the unzipped `enterprise-rag` folder, activate the venv, then run the seed script. Use the exact `ADMIN_EMAIL` and `ADMIN_PASSWORD` you set in `.env`:

```powershell
.\.venv\Scripts\Activate.ps1
python scripts\seed.py --email admin@example.com --password "your-admin-password"
```

Then ask things like *"What is multi-head attention?"* or *"How does Tesla make money?"*.

**macOS / Linux**: same steps, with `source .venv/bin/activate`, `cp .env.example .env` and forward slashes.

### Single-server mode

Build the frontend once and FastAPI serves it — one URL, like in production:

```powershell
cd frontend; npm run build; cd ..
uvicorn backend.app.main:app --port 8000      # open http://localhost:8000
```

---

## Docker

```bash
cp .env.example .env        # edit it (Windows: copy .env.example .env)
docker compose up --build   # app on http://localhost:8000, uses Ollama running on your machine
```

Variants:

```bash
docker compose --profile ollama up --build     # also runs Ollama in a container
                                               # add DOCKER_OLLAMA_URL=http://ollama:11434 to .env, then:
docker compose exec ollama ollama pull qwen3:8b
docker compose --profile redis up --build      # also runs Redis + ingestion worker
                                               # add DOCKER_REDIS_URL=redis://redis:6379/0 to .env first
docker compose --profile postgres up --build   # also runs PostgreSQL
                                               # set DATABASE_URL=postgresql://rag:change-me@postgres:5432/rag
```

The compose Postgres publishes port `5432` on your machine, so you can also run
the app/worker locally (outside Docker) against it with
`DATABASE_URL=postgresql://rag:change-me@localhost:5432/rag`, or inspect it with
a DB client (pgAdmin, DBeaver). `change-me` is only the dev default — set
`POSTGRES_PASSWORD` in `.env` and use the same value in `DATABASE_URL`. In
production, do not expose Postgres publicly: remove the port mapping or bind
it to `127.0.0.1` only.

Data (database, uploads, vector index) lives in the `rag-data` volume.

---

## Redis (optional)

Redis is an optional scaling layer. Without it the app is single-process:
indexing runs in a thread pool inside the API and rate limits are counted
in memory — perfect for local use and small deployments. Set `REDIS_URL`
when you want:

- **Ingestion queue + worker** — uploads return immediately and a separate
  worker process (`python -m backend.app.worker`) does the parsing,
  chunking and embedding. Jobs survive worker crashes: a job interrupted
  mid-indexing is put back on the queue at the next worker start, and a job
  that keeps failing is retried 3 times before the document is marked
  `failed`.
- **Shared rate limiting** — limits stay correct if you run more than one
  API instance.
- **Embedding cache** — repeated chunks/queries skip the embedding model
  (keyed by model + text hash, TTL via `EMBEDDING_CACHE_TTL_SECONDS`).
  Final answers are never cached.

If Redis is configured but unreachable, the app does not crash: it logs a
warning, falls back to in-process mode, and `/ready` reports Redis as
`degraded` (the probe itself still passes).

**With Docker** (recommended): add `DOCKER_REDIS_URL=redis://redis:6379/0`
to `.env`, then:

```bash
docker compose --profile redis up --build   # app + Redis + worker
```

Plain `docker compose up` is unchanged and uses no Redis.

**Without Docker**: run any Redis (e.g. `docker run -p 6379:6379 redis:7-alpine`)
and set `REDIS_URL=redis://localhost:6379/0` in `.env`. `python start.py`
then starts the worker for you; if you launch the API manually, start the
worker yourself in a second terminal:

```powershell
.\.venv\Scripts\python.exe -m backend.app.worker
```

Run **exactly one worker** per data volume: ChromaDB is embedded on local
disk, so concurrent writers are not supported. On Render, you can add a
Key Value (Redis) instance and set `REDIS_URL` from its internal URL, but
the worker then needs its own background-worker service (paid), so
`render.yaml` does not include it by default.

---

## Database migrations

Fresh installs need no migration step: on startup the app creates any
missing tables (`SQLModel.metadata.create_all`). That never *alters*
existing tables, so schema changes to a database that already holds data go
through [Alembic](https://alembic.sqlalchemy.org). Migrations read
`DATABASE_URL` from the same project-root `.env` the app uses.

```powershell
# One time, on a database that already exists (created by create_all):
.\.venv\Scripts\python.exe -m alembic stamp head

# After pulling a version with new migrations:
.\.venv\Scripts\python.exe -m alembic upgrade head

# When you change backend/app/models.py, generate the migration:
.\.venv\Scripts\python.exe -m alembic revision --autogenerate -m "describe the change"
```

Review autogenerated migrations before applying them (SQLite cannot alter
some constraints in place; PostgreSQL can). `alembic check` reports whether
the models and the migrated schema have drifted apart.

---

## Deploy to Render (free LLM via Groq)

Ollama needs a GPU-sized machine, so for a cheap cloud deploy point the app at an OpenAI-compatible API. [Groq](https://console.groq.com) has a free tier.

1. Push this repo to GitHub.
2. Create a free API key at Groq.
3. In Render, create a **free PostgreSQL** database first and copy its **Internal Database URL** (production refuses to start without `DATABASE_URL`; the free database expires after 30 days).
4. In Render: **New + → Blueprint**, pick the repo. `render.yaml` sets everything up on the **free** plan. Fill in `ADMIN_EMAIL`, `ADMIN_PASSWORD` (12+ characters), `OPENAI_API_KEY` (your Groq key), `DATABASE_URL` (from step 3) and `CORS_ORIGINS` (your Render URL, e.g. `https://enterprise-rag.onrender.com`; fix it in Environment settings after the first deploy if the exact URL differs, then redeploy).
5. Wait for the deploy, open `/ready`, sign in as admin and upload a shared document. Testers can then register their own account, upload documents into their private workspace, and chat over them.

Notes:
- The blueprint is a **public demo**: free plan (sleeps after ~15 minutes idle, ~1 minute to wake; uploaded files and the vector index are **wiped on every restart/deploy**), open registration via the explicit `PUBLIC_DEMO=true` opt-in, per-user workspaces so testers cannot see each other's documents, and a 25-document cap per user. For real company use set `ALLOW_REGISTRATION=false`, `PUBLIC_DEMO=false`, switch to the **Starter** plan and add a persistent disk mounted at `/app/data`.
- **The demo never goes paid.** If the free LLM quota runs out, users see *"This free demo has reached its usage limit and is temporarily shut down. Please try again tomorrow."* instead of a provider error, and the owner gets an alert (log warning + `quota_exceeded` entry in the admin Audit tab + optional `ALERT_WEBHOOK_URL` POST, throttled to once/hour). To shut the demo down manually at any time, set `DEMO_SHUTDOWN=true` in Render → Environment: chat and registration return the shutdown message while health/login/documents keep working; set it back to `false` to reopen. For a zero-bill guarantee, do not add a payment card or enable a paid tier on the Groq/Render accounts.
- The local embedding model needs roughly 300–500 MB RAM. On a 512 MB instance use `EMBEDDING_PROVIDER=openai` with an embeddings-capable API (Groq has no embeddings endpoint; OpenAI does).

Any Docker host works the same way (Railway, Fly.io, a VPS, Azure Container Apps, AWS ECS...).

---

## Configuration

All settings come from environment variables / `.env`. See [`.env.example`](.env.example) for the full list with comments.

| Variable | Default | What it does |
|---|---|---|
| `ENVIRONMENT` | `development` | `production` enforces a strong `SECRET_KEY` and no CORS `*` |
| `SECRET_KEY` | `change-me-in-production` | JWT signing key — **set a random 32+ char value** |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` | – | First admin account, created on startup |
| `ALLOW_REGISTRATION` | `true` | Allow self sign-up (new accounts are `user`, each with a private workspace) |
| `PUBLIC_DEMO` | `false` | Explicit opt-in that lets production run with open registration (public demo only) |
| `DEMO_SHUTDOWN` | `false` | Manual kill switch: `true` = chat + registration 503 with shutdown message |
| `ALERT_WEBHOOK_URL` | _(empty)_ | Optional JSON POST alert on quota/shutdown (throttled 1/hour/event) |
| `MAX_DOCUMENTS_PER_USER` | `50` | Private-workspace document cap per user (`0` = unlimited; admins/shared unlimited) |
| `CORS_ORIGINS` | `http://localhost:5173,...` | Comma-separated browser origins allowed |
| `RATE_LIMIT_PER_MINUTE` / `CHAT_RATE_LIMIT_PER_MINUTE` | `120` / `20` | Per-user request limits |
| `DATA_DIR` | `./data` | SQLite DB, uploads and vector index |
| `DATABASE_URL` | _(SQLite)_ | `postgresql://user:pass@host:5432/db` for Postgres |
| `MAX_UPLOAD_MB` | `20` | Max upload size per file |
| `REDIS_URL` | _(empty)_ | Optional Redis: ingestion queue + worker, shared rate limits, embedding cache. Empty = single-process mode |
| `LLM_PROVIDER` | `ollama` | `ollama`, `openai` (any compatible API) or `fake` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Where Ollama runs |
| `OLLAMA_MODEL` | `qwen3:8b` | Exact name from `ollama list` (`qwen2.5:7b` also works) |
| `OPENAI_BASE_URL` / `OPENAI_API_KEY` / `OPENAI_MODEL` | OpenAI | Any OpenAI-compatible endpoint |
| `EMBEDDING_PROVIDER` | `local` | `local` (ONNX MiniLM), `sentence-transformers`, `openai`, `fake` |
| `EMBEDDING_MODEL` | `all-MiniLM-L6-v2` | Model for `sentence-transformers` |
| `CHUNK_SIZE` / `CHUNK_OVERLAP` | `1000` / `150` | Characters per chunk / overlap |
| `TOP_K_VECTOR` / `TOP_K_KEYWORD` / `TOP_K_FINAL` | `20` / `20` / `5` | Candidates per retriever / passages sent to the LLM |
| `RERANKER` | `embedding` | `none`, `embedding`, `cross-encoder` |
| `QUERY_REWRITE` | `true` | Rewrite follow-up questions using chat history |
| `EVAL_ENABLED` | `true` | Score every answer for the admin dashboard |
| `SELF_CORRECTION` / `FAITHFULNESS_THRESHOLD` / `MAX_RETRIES` | `true` / `0.6` / `1` | Retry low-faithfulness answers (non-streaming endpoint) |

Changing the embedding provider or model requires re-indexing documents (Documents page → re-index, or delete and upload again).

---

## API overview

Interactive docs at `/api/docs`. All `/api/*` routes except auth need `Authorization: Bearer <token>`.

| Method | Route | Who | Description |
|---|---|---|---|
| GET | `/health` | public | Liveness |
| GET | `/ready` | public | Readiness: database, vector store, LLM (model pulled?), embeddings |
| POST | `/api/auth/register` | public | Create account (first account ever becomes admin) |
| POST | `/api/auth/login/json` | public | Email + password → JWT |
| GET | `/api/auth/me` | user | Current user |
| GET / PATCH | `/api/auth/users[/{id}]` | admin | List users, change role, enable/disable |
| GET | `/api/documents` | user | Document library with status |
| POST | `/api/documents` | admin | Upload files (multipart `files`) → background indexing |
| POST | `/api/documents/{id}/reindex` | admin | Re-index a document |
| DELETE | `/api/documents/{id}` | admin | Delete document and its vectors |
| POST | `/api/chat/stream` | user | Ask a question — SSE events `meta` (citations), `token`, `done` / `error` |
| POST | `/api/chat` | user | Ask a question — full JSON answer with evaluation + self-correction |
| GET / DELETE | `/api/chat/conversations[/{id}]` | user | Your conversations and messages |
| GET | `/api/admin/traces[/{id}]` | admin | Query traces with retrieved chunks, scores, pipeline stages |
| GET | `/api/admin/stats` | admin | Usage, quality and feedback-satisfaction stats |
| GET | `/api/admin/unanswered` | admin | Knowledge gaps: grouped unanswered questions |
| GET | `/api/admin/audit` | admin | Audit log (filter with `?action=`) |
| PATCH | `/api/documents/{id}/visibility` | admin | Set document access: `all` / `admin_only` / `restricted` |
| POST | `/api/chat/feedback` | user | Thumbs up/down (+ optional reason) on an answer |

Example:

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login/json -H "Content-Type: application/json" \
  -d '{"email":"admin@example.com","password":"..."}' | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
curl -s -X POST localhost:8000/api/chat -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"message":"What is multi-head attention?"}'
```

---

## Development

```bash
pytest                       # backend tests (no network or model needed)
ruff check backend scripts   # lint
cd frontend && npm run build # type-check + production build
```

CI (GitHub Actions) runs lint, tests, the frontend build and a Docker build on every push.

### Golden-set evaluation

`eval/golden.json` holds sample questions with expected sources/keywords over
`sample_docs/`. With the documents indexed, run:

```bash
python scripts/run_golden.py            # real providers from .env
LLM_PROVIDER=fake EMBEDDING_PROVIDER=fake python scripts/run_golden.py
```

It prints per-question pass/fail plus aggregate faithfulness/relevancy and
exits non-zero below the pass threshold — run it after retrieval changes.

## Scaling notes

- Run **one uvicorn worker per container**: the BM25 index lives in memory (with Redis, the API reloads it automatically when the ingestion worker indexes a document).
- Set `REDIS_URL` and run the ingestion worker (`python -m backend.app.worker`, or the compose `redis` profile) to move indexing out of the API and share rate limits + the embedding cache. Run exactly one ingestion worker per data volume — ChromaDB is embedded on local disk.
- To scale beyond that, run several API containers behind a load balancer with PostgreSQL and Redis, and move vectors to a server (pgvector or a Chroma server) so the data volume is no longer shared local disk.

## License

MIT — see [LICENSE](LICENSE).
