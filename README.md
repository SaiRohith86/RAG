# Enterprise RAG

A production-ready **retrieval-augmented generation (RAG)** web app: upload your company's documents, then ask questions in a chat and get answers that cite the exact document and page they came from.

It runs **fully local and free** with [Ollama](https://ollama.com) (default model `qwen3:8b`), or in the cloud with any **OpenAI-compatible API** (OpenAI, Groq, OpenRouter, ...).

\## Screenshots



\### Chat Interface

!\[Chat Interface](Docs/Screenshots/chat.png)



\### Document Management

!\[Document Management](Docs/Screenshots/documents.png)



\### Admin Dashboard

!\[Admin Dashboard](Docs/Screenshots/admin.png)

\---

## Features

**Retrieval quality**

* **Hybrid search**: semantic vector search (ChromaDB) **+** BM25 keyword search, merged with **Reciprocal Rank Fusion**
* **Reranking** of the fused candidates (built-in embedding reranker, or an optional cross-encoder)
* **History-aware query rewriting**: follow-ups like "and what about their revenue?" become standalone search queries
* **Cited answers**: inline `\\\[1]`, `\\\[2]` markers that open the source passage (document, page, section, snippet)
* **Evaluation** (LLM-as-judge): faithfulness, answer relevancy, context precision and context recall for each answer
* **Self-correction**: if faithfulness is below the threshold, the answer is regenerated with a stricter prompt

**Enterprise features**

* JWT authentication with **roles**: `admin` (shared library, users, own traces) and `user` (own private workspace + chat); optional **Sign in with Google** alongside email/password
* First admin created automatically from env; optional self-registration (off for invite-only companies)
* **Rate limiting** per user / IP, separate chat limit (shared across instances when Redis is configured)
* Upload validation: PDF / TXT / Markdown / DOCX, size limit, file-signature check, **SHA-256 duplicate detection**
* **Scanned PDFs (OCR)**: pages with no extractable text are rendered and read with **Tesseract OCR**, then chunked/indexed/cited like normal text (mixed PDFs OCR only their scanned pages; status shows `OCR (scanned PDF)` while it runs)
* **Background ingestion** with live status (`uploaded → parsing → ocr (scanned PDFs) → chunking → indexing → indexed / failed`), auto-resume after restart; optional **Redis queue + worker** so indexing never blocks the API
* Per-user **conversation history**
* **Per-user workspaces (private by design)**: every user uploads into a private workspace only they can search — admins cannot read private documents, chunks or questions, they see aggregate counts/storage only. Admin uploads form the shared company library. Duplicate detection is scoped per workspace
* **Knowledge gaps**: admin report grouping their own unanswered / low-quality questions so missing documents are obvious (other users' questions stay private)
* **Admin dashboard**: traces with retrieved chunks and evaluation scores, usage stats, user management
* **Structured JSON logs** with request IDs (`X-Request-ID`), `/health` (liveness) and `/ready` (readiness) probes
* Secure defaults: CORS allow-list from env, security headers, refuses to start in production with a weak `SECRET\\\_KEY`
* SQLite by default, **PostgreSQL** via `DATABASE\\\_URL`; optional **Redis** (queue, shared rate limits, embedding cache) via `REDIS\\\_URL`
* **Streaming** answers over Server-Sent Events

**Frontend**: React + TypeScript + Vite + Tailwind. Login, streaming chat with clickable citations, document library with drag-and-drop upload, admin dashboard, light/dark mode.

\---

## Architecture

```mermaid
flowchart LR
    U\\\[Browser<br/>React SPA] -- JWT / SSE --> API\\\[FastAPI]
    subgraph Backend
        API --> AUTH\\\[Auth \\\& roles<br/>rate limits]
        API --> ING\\\[Ingestion worker<br/>parse → chunk → embed]
        API --> RAG\\\[RAG pipeline]
        RAG --> RW\\\[Query rewrite<br/>with chat history]
        RW --> HS{Hybrid search}
        HS --> VS\\\[(ChromaDB<br/>vectors)]
        HS --> BM\\\[BM25<br/>keyword index]
        VS --> RRF\\\[Reciprocal<br/>Rank Fusion]
        BM --> RRF
        RRF --> RR\\\[Reranker]
        RR --> GEN\\\[LLM answer<br/>with citations]
        GEN --> EV\\\[Evaluator +<br/>self-correction]
    end
    ING --> VS
    ING --> DB\\\[(SQLite / Postgres<br/>users, docs, chunks,<br/>chats, traces)]
    EV --> DB
    GEN <--> LLM\\\[\\\[Ollama qwen3:8b<br/>or OpenAI-compatible API]]
    ING -. optional .-> REDIS\\\[(Redis<br/>queue · rate limits<br/>embedding cache)]
    AUTH -. optional .-> REDIS
```

```
backend/app/
  main.py            app setup, middleware, error handlers, serves the built frontend
  config.py          all settings (pydantic-settings, read from .env)
  models.py          User, Document, Chunk, Conversation, Message, Trace, TraceChunk
  api/               auth, documents, chat (SSE), admin, health
  services/          parsing, chunking, embeddings, llm, vector\\\_store, keyword\\\_search,
                     fusion (RRF), rerank, retrieval, rag, evaluation, ingestion
backend/tests/       pytest suite (fake LLM + fake embeddings, no network needed)
frontend/            React app (Vite)
scripts/seed.py      upload a folder of documents through the API
sample\\\_docs/         demo data (public "Attention Is All You Need" paper + company articles), safe to delete
```

\---

## Quick start (local, Windows)

You need **Python 3.10+**, **Node.js 20+** and **Ollama**.

### Easiest: one command

From the project folder in PowerShell:

```powershell
python start.py
```

First run sets up the venv and dependencies, copies `.env.example` to `.env` and pauses so you can set `ADMIN\\\_EMAIL`, `ADMIN\\\_PASSWORD` and `SECRET\\\_KEY`, checks Ollama/`qwen3:8b`, then starts the backend and frontend and opens the app. Use `python start.py --check` to only verify Python/Node/Ollama/`.env` without starting anything.

The manual steps below do the same thing window by window.

### 1\. Pick your model

```powershell
ollama list
```

Copy the exact model name into `OLLAMA\\\_MODEL` in `.env` (next step). Recommended: `qwen3:8b` (best answers). `qwen2.5:7b` also works well; `qwen3.5:4b` is a lighter, faster option. If you don't have one yet: `ollama pull qwen3:8b`.

Qwen3-style "thinking" output is turned off automatically (`think: false`) and any `<think>` text is stripped, so answers come back clean.

### 2\. Backend

From the project folder in PowerShell:

```powershell
python -m venv .venv
.\\\\.venv\\\\Scripts\\\\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
pip install -r backend\\\\requirements-dev.txt
copy .env.example .env                # then edit .env: ADMIN\\\_EMAIL, ADMIN\\\_PASSWORD, OLLAMA\\\_MODEL
uvicorn backend.app.main:app --reload --port 8000
```

Check it: open http://localhost:8000/ready — every check should say `"ok": true`. If the LLM check says the model is not pulled, fix `OLLAMA\\\_MODEL` or run the `ollama pull` command it shows. The first start downloads the small embedding model (\~80 MB) once.

API docs (Swagger): http://localhost:8000/api/docs

### 3\. Frontend (second PowerShell window)

Open a **second** PowerShell window (leave the backend running in the first), go to the unzipped `enterprise-rag` folder, then:

```powershell
cd frontend
npm install
npm run dev
```

Open http://localhost:5173 and sign in with the `ADMIN\\\_EMAIL` / `ADMIN\\\_PASSWORD` from `.env`.

### 4\. Load the sample documents (optional)

With the backend still running in the first window, open a **third** PowerShell window, go to the unzipped `enterprise-rag` folder, activate the venv, then run the seed script. Use the exact `ADMIN\\\_EMAIL` and `ADMIN\\\_PASSWORD` you set in `.env`:

```powershell
.\\\\.venv\\\\Scripts\\\\Activate.ps1
python scripts\\\\seed.py --email admin@example.com --password "your-admin-password"
```

Then ask things like *"What is multi-head attention?"* or *"How does Tesla make money?"*.

**macOS / Linux**: same steps, with `source .venv/bin/activate`, `cp .env.example .env` and forward slashes.

### Single-server mode

Build the frontend once and FastAPI serves it — one URL, like in production:

```powershell
cd frontend; npm run build; cd ..
uvicorn backend.app.main:app --port 8000      # open http://localhost:8000
```

\---

## Docker

```bash
cp .env.example .env        # edit it (Windows: copy .env.example .env)
docker compose up --build   # app on http://localhost:8000, uses Ollama running on your machine
```

Variants:

```bash
docker compose --profile ollama up --build     # also runs Ollama in a container
                                               # add DOCKER\\\_OLLAMA\\\_URL=http://ollama:11434 to .env, then:
docker compose exec ollama ollama pull qwen3:8b
docker compose --profile redis up --build      # also runs Redis + ingestion worker
                                               # add DOCKER\\\_REDIS\\\_URL=redis://redis:6379/0 to .env first
docker compose --profile postgres up --build   # also runs PostgreSQL
                                               # set DATABASE\\\_URL=postgresql://rag:change-me@postgres:5432/rag
```

Data (database, uploads, vector index) lives in the `rag-data` volume.

\---

## Redis (optional)

Redis is an optional scaling layer. Without it the app is single-process:
indexing runs in a thread pool inside the API and rate limits are counted
in memory — perfect for local use and small deployments. Set `REDIS\\\_URL`
when you want:

* **Ingestion queue + worker** — uploads return immediately and a separate
worker process (`python -m backend.app.worker`) does the parsing,
chunking and embedding. Jobs survive worker crashes: a job interrupted
mid-indexing is put back on the queue at the next worker start, and a job
that keeps failing is retried 3 times before the document is marked
`failed`.
* **Shared rate limiting** — limits stay correct if you run more than one
API instance.
* **Embedding cache** — repeated chunks/queries skip the embedding model
(keyed by model + text hash, TTL via `EMBEDDING\\\_CACHE\\\_TTL\\\_SECONDS`).
Final answers are never cached.

If Redis is configured but unreachable, the app does not crash: it logs a
warning, falls back to in-process mode, and `/ready` reports Redis as
`degraded` (the probe itself still passes).

**With Docker** (recommended): add `DOCKER\\\_REDIS\\\_URL=redis://redis:6379/0`
to `.env`, then:

```bash
docker compose --profile redis up --build   # app + Redis + worker
```

Plain `docker compose up` is unchanged and uses no Redis.

**Without Docker**: run any Redis (e.g. `docker run -p 6379:6379 redis:7-alpine`),
set `REDIS\\\_URL=redis://localhost:6379/0` in `.env`, start the API as usual,
and start the worker in a second terminal:

```powershell
.\\\\.venv\\\\Scripts\\\\python.exe -m backend.app.worker
```

Run **exactly one worker** per data volume: ChromaDB is embedded on local
disk, so concurrent writers are not supported. On Render, you can add a
Key Value (Redis) instance and set `REDIS\\\_URL` from its internal URL, but
the worker then needs its own background-worker service (paid), so
`render.yaml` does not include it by default.

\---

## Deploy to Render (free LLM via Groq)

Ollama needs a GPU-sized machine, so for a cheap cloud deploy point the app at an OpenAI-compatible API. [Groq](https://console.groq.com) has a free tier.

1. Push this repo to GitHub.
2. Create a free API key at Groq.
3. In Render: **New + → Blueprint**, pick the repo. `render.yaml` sets everything up. Fill in `ADMIN\\\_EMAIL`, `ADMIN\\\_PASSWORD`, `OPENAI\\\_API\\\_KEY` (your Groq key) and `CORS\\\_ORIGINS` (your Render URL, e.g. `https://enterprise-rag.onrender.com`).
4. Wait for the deploy, open `/ready`, then sign in and upload documents.

Notes:

* The blueprint uses the **Starter** plan because uploaded files and the vector index need a **persistent disk**. On the **free** plan, remove the `disk:` block — it works, but the instance sleeps after \~15 minutes idle and **data is wiped on every restart/deploy**, so it's only good for demos.
* For production, add a Render PostgreSQL database and set `DATABASE\\\_URL`.
* The local embedding model needs roughly 300–500 MB RAM. On a 512 MB instance use `EMBEDDING\\\_PROVIDER=openai` with an embeddings-capable API (Groq has no embeddings endpoint; OpenAI does).

Any Docker host works the same way (Railway, Fly.io, a VPS, Azure Container Apps, AWS ECS...).

### Hybrid: use your local Ollama when it's on, Groq otherwise

Set `LOCAL_LLM_BASE_URL` + `LOCAL_LLM_API_KEY` on the deployed app and every LLM call (chat, query rewrite, judge) first tries your local model, falling back to the cloud provider automatically when your machine is off or unreachable — local answers also save cloud quota. `/ready` reports `local_llm.reachable` without failing when the laptop is off.

Ollama has **no authentication — never tunnel its raw port 11434**. Run the included token-protected proxy on your machine and tunnel only that:

```powershell
$env:OLLAMA_PROXY_TOKEN = "<long random token>"
python scripts\ollama_proxy.py          # 127.0.0.1:11435, chat/models only
cloudflared tunnel --url http://localhost:11435
```

Then set `LOCAL_LLM_BASE_URL=https://<tunnel-hostname>/v1` and `LOCAL_LLM_API_KEY=<same token>` in Render → Environment. Quick tunnels get a new hostname on every restart (update the env var each time); a named Cloudflare tunnel (needs a domain) or Tailscale Funnel gives a stable URL. If a local answer drops mid-stream, the user is asked to retry rather than silently restarting on the cloud.

\---

### Sign in with Google (optional, free)

Email/password always works. To also offer **Continue with Google**:

1. In [Google Cloud Console](https://console.cloud.google.com/) create (or pick) a project — no billing account or card is needed for OAuth.
2. APIs & Services → OAuth consent screen: External, app name + your email, scopes `openid`, `email`, `profile`. While the app is in *Testing*, add testers under Test users; publish it when ready for anyone.
3. APIs & Services → Credentials → Create credentials → OAuth client ID → **Web application**. Add the authorized redirect URI exactly: `https://<your-service>.onrender.com/api/auth/google/callback` (locally `http://localhost:8000/api/auth/google/callback`).
4. Set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and `GOOGLE_REDIRECT_URI` (the same URI) in Render → Environment (or local `.env`) and redeploy/restart. The button appears only when configured.

First Google sign-in creates a normal `user` account with a private workspace (registration gates still apply); if the verified Google email matches an existing password account, the two are linked and password login keeps working. The app issues its own JWT — Google tokens are never stored.

### Privacy model

Private workspaces are owner-only, **admins included**: an admin cannot list, open, retrieve, reindex or delete another user's private documents, and cannot read their chat questions, answers or traces. The admin dashboard shows aggregates for private workspaces (document count, storage, chunks) and audit events with private filenames redacted. Shared-library documents remain fully admin-managed, and account management (roles, enable/disable) is unchanged.

## Configuration

All settings come from environment variables / `.env`. See [`.env.example`](.env.example) for the full list with comments.

|Variable|Default|What it does|
|-|-|-|
|`ENVIRONMENT`|`development`|`production` enforces a strong `SECRET\\\_KEY` and no CORS `\\\*`|
|`SECRET\\\_KEY`|`change-me-in-production`|JWT signing key — **set a random 32+ char value**|
|`ADMIN\\\_EMAIL` / `ADMIN\\\_PASSWORD`|–|First admin account, created on startup|
|`ALLOW\\\_REGISTRATION`|`true`|Allow self sign-up (new accounts are `user`, each with a private workspace)|
|`GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET`|_(empty)_|Optional Google sign-in; empty = button hidden. Free OAuth Web client, no billing|
|`GOOGLE_REDIRECT_URI`|_(derived)_|Must match the redirect URI registered in Google Cloud exactly, e.g. `https://your-app.onrender.com/api/auth/google/callback`|
|`CORS\\\_ORIGINS`|`http://localhost:5173,...`|Comma-separated browser origins allowed|
|`RATE\\\_LIMIT\\\_PER\\\_MINUTE` / `CHAT\\\_RATE\\\_LIMIT\\\_PER\\\_MINUTE`|`120` / `20`|Per-user request limits|
|`DATA\\\_DIR`|`./data`|SQLite DB, uploads and vector index|
|`DATABASE\\\_URL`|*(SQLite)*|`postgresql://user:pass@host:5432/db` for Postgres|
|`MAX\\\_UPLOAD\\\_MB`|`20`|Max upload size per file|
|`OCR_ENABLED`|`true`|OCR scanned (image-only) PDF pages with Tesseract|
|`OCR_MAX_PAGES`|`50`|Max scanned pages OCR'd per document (`render.yaml` sets `20` for free-tier RAM)|
|`OCR_LANGUAGE` / `OCR_DPI`|`eng` / `200`|Tesseract language code(s) / render resolution|
|`OCR_TESSERACT_PATH`|_(empty)_|Explicit tesseract binary path; empty = `PATH`, then default Windows install folder|
|`REDIS\\\_URL`|*(empty)*|Optional Redis: ingestion queue + worker, shared rate limits, embedding cache. Empty = single-process mode|
|`LLM\\\_PROVIDER`|`ollama`|`ollama`, `openai` (any compatible API) or `fake`|
|`OLLAMA\\\_BASE\\\_URL`|`http://localhost:11434`|Where Ollama runs|
|`OLLAMA\\\_MODEL`|`qwen3:8b`|Exact name from `ollama list` (`qwen2.5:7b` also works)|
|`OPENAI\\\_BASE\\\_URL` / `OPENAI\\\_API\\\_KEY` / `OPENAI\\\_MODEL`|OpenAI|Any OpenAI-compatible endpoint|
|`EMBEDDING\\\_PROVIDER`|`local`|`local` (ONNX MiniLM), `sentence-transformers`, `openai`, `fake`|
|`EMBEDDING\\\_MODEL`|`all-MiniLM-L6-v2`|Model for `sentence-transformers`|
|`CHUNK\\\_SIZE` / `CHUNK\\\_OVERLAP`|`1000` / `150`|Characters per chunk / overlap|
|`TOP\\\_K\\\_VECTOR` / `TOP\\\_K\\\_KEYWORD` / `TOP\\\_K\\\_FINAL`|`20` / `20` / `5`|Candidates per retriever / passages sent to the LLM|
|`RERANKER`|`embedding`|`none`, `embedding`, `cross-encoder`|
|`QUERY\\\_REWRITE`|`true`|Rewrite follow-up questions using chat history|
|`EVAL\\\_ENABLED`|`true`|Score every answer for the admin dashboard|
|`SELF\\\_CORRECTION` / `FAITHFULNESS\\\_THRESHOLD` / `MAX\\\_RETRIES`|`true` / `0.6` / `1`|Retry low-faithfulness answers (non-streaming endpoint)|

Changing the embedding provider or model requires re-indexing documents (Documents page → re-index, or delete and upload again).

### Scanned PDFs (OCR)

A scanned PDF is just pictures of pages — there is no text to extract. When a PDF page yields no (or near-no) text, the app renders that page to an image and reads it with [Tesseract](https://github.com/tesseract-ocr/tesseract) (free, open-source), then chunks and indexes the result with normal page citations. This is **per page**: a mixed PDF (typed pages + scanned appendix) OCRs only the scanned pages, and a normal text PDF never touches OCR. While OCR runs, the document status shows `OCR (scanned PDF)`.

Tesseract is a system binary, not a pip package — install it once:

```powershell
# Windows
winget install -e --id UB-Mannheim.TesseractOCR
tesseract --version   # verify (open a NEW terminal; the app also checks
                      # C:\Program Files\Tesseract-OCR automatically)
```

```bash
# Debian/Ubuntu
sudo apt install tesseract-ocr
# Docker / Render: already included in this app's image — nothing to do,
# a redeploy picks it up automatically.
```

Honest limits:

- **Slow**: seconds per page. A 50-page scan can take minutes; the document sits in `OCR (scanned PDF)` status meanwhile.
- **Print only**: handwriting, faint/blurred scans and dense tables read poorly or not at all. If OCR finds no readable text, the upload fails with that message instead of indexing garbage.
- **Page cap**: documents with more than `OCR_MAX_PAGES` scanned pages (default 50) are refused with a clear error rather than hanging the worker — split the PDF, or raise the cap if the server can take it.
- **RAM on Render free**: free instances have 512 MB and OCR is the heaviest thing the app does, so `render.yaml` caps OCR at 20 pages. Large scans may still be slow or run out of memory on free; locally (your own machine) it is fine.
- **Language**: `OCR_LANGUAGE=eng` by default. For other languages install the Tesseract language pack first (e.g. `sudo apt install tesseract-ocr-hin`, or tick it in the Windows installer) and set `OCR_LANGUAGE` (combinations work: `eng+hin`).
- If Tesseract is missing, scanned uploads fail with install instructions in the error message; text PDFs are unaffected. Set `OCR_ENABLED=false` to turn the fallback off entirely.

\---

## API overview

Interactive docs at `/api/docs`. All `/api/\\\*` routes except auth need `Authorization: Bearer <token>`.

|Method|Route|Who|Description|
|-|-|-|-|
|GET|`/health`|public|Liveness|
|GET|`/ready`|public|Readiness: database, vector store, LLM (model pulled?), embeddings|
|POST|`/api/auth/register`|public|Create account (first account ever becomes admin)|
|POST|`/api/auth/login/json`|public|Email + password → JWT|
|GET|`/api/auth/google/login`|public|Start Google sign-in (404 when not configured)|
|GET|`/api/auth/me`|user|Current user|
|GET / PATCH|`/api/auth/users\\\[/{id}]`|admin|List users, change role, enable/disable|
|GET|`/api/documents`|user|Document library with status|
|POST|`/api/documents`|admin|Upload files (multipart `files`) → background indexing|
|POST|`/api/documents/{id}/reindex`|admin|Re-index a document|
|DELETE|`/api/documents/{id}`|admin|Delete document and its vectors|
|POST|`/api/chat/stream`|user|Ask a question — SSE events `meta` (citations), `token`, `done` / `error`|
|POST|`/api/chat`|user|Ask a question — full JSON answer with evaluation + self-correction|
|GET / DELETE|`/api/chat/conversations\\\[/{id}]`|user|Your conversations and messages|
|GET|`/api/admin/traces\\\[/{id}]`|admin|Admin's own traces with retrieved chunks, scores, pipeline stages (other users' questions are private)|
|GET|`/api/admin/stats`|admin|Usage and quality stats|

Example:

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/login/json -H "Content-Type: application/json" \\\\
  -d '{"email":"admin@example.com","password":"..."}' | python -c "import sys,json;print(json.load(sys.stdin)\\\['access\\\_token'])")
curl -s -X POST localhost:8000/api/chat -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \\\\
  -d '{"message":"What is multi-head attention?"}'
```

\---

## Development

```bash
pytest                       # backend tests (no network or model needed)
ruff check backend scripts   # lint
cd frontend \\\&\\\& npm run build # type-check + production build
```

CI (GitHub Actions) runs lint, tests, the frontend build and a Docker build on every push.

## Scaling notes

* Run **one uvicorn worker per container**: the BM25 index lives in memory (with Redis, the API reloads it automatically when the ingestion worker indexes a document).
* Set `REDIS\\\_URL` and run the ingestion worker (`python -m backend.app.worker`, or the compose `redis` profile) to move indexing out of the API and share rate limits + the embedding cache. Run exactly one ingestion worker per data volume — ChromaDB is embedded on local disk.
* To scale beyond that, run several API containers behind a load balancer with PostgreSQL and Redis, and move vectors to a server (pgvector or a Chroma server) so the data volume is no longer shared local disk.

## License

MIT — see [LICENSE](LICENSE).

