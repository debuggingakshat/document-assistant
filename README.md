<p align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/meridian-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="frontend/public/meridian-logo-light.png">
    <img alt="Meridian Research" src="frontend/public/meridian-logo-dark.png" height="46">
  </picture>
</p>

# Meridian Research Document Assistant

A full-stack RAG assistant for querying SEC 10-K filings — hybrid retrieval (pgvector + full-text search), 4-gate hallucination grounding, and streaming PydanticAI reasoning.

<p align="left">
  <a href="https://document-assistant-black.vercel.app"><img src="https://img.shields.io/badge/demo-live-000000?style=flat-square&logo=vercel&logoColor=white" alt="Live Demo" /></a>
  <a href="#complete-from-scratch-redevelopment-guide"><img src="https://img.shields.io/badge/quickstart-setup%20guide-orange?style=flat-square" alt="Quickstart" /></a>
  <a href="#automated-verification--benchmark-suite"><img src="https://img.shields.io/badge/tests-pytest-blue?style=flat-square&logo=pytest&logoColor=white" alt="Tests" /></a>
  <a href="#tech-stack"><img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20React%20%2B%20Supabase-informational?style=flat-square" alt="Tech Stack" /></a>
  <a href="#documentation"><img src="https://img.shields.io/badge/docs-project%20guides-blue?style=flat-square" alt="Documentation" /></a>
</p>

---

## Retrieval benchmark

The [15 evaluation cases](backend/scripts/benchmark_labels.py) use six SEC filings. The original results below are historical. Two incorrect segment totals and several keyword-only targets made those scores unreliable. No results have been measured with the corrected labels.

> [!NOTE]
> **Key Operational Invariants & Scale:**
> - **Corpus Scale**: 2,793 chunks indexed across 25 audited SEC 10-K filings (FY2021–FY2025 for AAPL, AMZN, GOOGL, MSFT, and NVDA) with an 8.58 MB `pgvector` RAM footprint.
> - **Zero-Cost High-Availability**: 2,160+ queries/day operated entirely at **$0.00/month** through a 2D waterfall key/model rotation cascade (2 Gemini API keys $\times$ 6 fallback models).
> - **Deterministic Grounding**: The validator checks citation provenance, issuer, inline markers and quoted evidence before displaying a filing answer.
> - **Automated Test Coverage**: Offline tests cover retrieval, parsing, grounding, and streaming APIs.

---

## Documentation

Start with the [client brief](docs/client-brief.md) for the research questions and the [architecture guide](docs/architecture.md) for the original design. The service guides cover setup and implementation.

| Reference Document | Section / Focus | Key Concepts Covered |
| :--- | :--- | :--- |
| **[`backend/app/assistant/instructions.md`](backend/app/assistant/instructions.md)** | **Core Agent Compliance & Prompt Directives** | 5-Tier Scope Guardrails (Categories A–E), mandatory in-line citation contracts, dynamic thread onboarding, and anti-repetition conversational dynamics. |
| **[`backend/app/assistant/README.md`](backend/app/assistant/README.md)** | **PydanticAI Reasoning Engine** | Structured output schemas (`GroundedAnswer`), runtime tool execution (`search_filings`, `read_chunk`), and the 2D waterfall failover cascade. |
| **[`backend/app/retrieval/README.md`](backend/app/retrieval/README.md)** | **Hybrid Retrieval Engine** | Dense vector search (`gemini-embedding-001` 768-d), Sparse full-text search (`ts_rank_cd`), RRF ($k=40$), query expansion, and neighbor chunk fusion. |
| **[`backend/app/grounding/README.md`](backend/app/grounding/README.md)** | **4-Gate Grounding Safety Engine** | Gate 1 (UUID Provenance), Gate 2 (Ticker Integrity), Gate 3 (Footnote Sync), and Gate 4 (Verbatim Substring Matching). |
| **[`backend/README.md`](backend/README.md)** | **FastAPI Backend Service** | Async ASGI streaming protocol, SSE data-stream event format, Alembic database migrations, and Supabase service-role authentication. |
| **[`frontend/README.md`](frontend/README.md)** | **React 19 + TypeScript Client** | Zero-latency draft pattern, 4px subtle table micro-scrollbar, real-time pipeline status stepper, rotating starter library, and citation inspection sheets. |
| **[`data/README.md`](data/README.md)** | **SEC EDGAR Ingestion Pipeline** | SEC EDGAR automated retrieval, HTML table normalization, Docling conversion, and resumable chunk ingestion. |
| **[`docs/architecture.md`](docs/architecture.md)** | **System Architectural Specification** | Topological request-response flow diagrams, database schemas, and streaming contracts. |
| **[`docs/client-brief.md`](docs/client-brief.md)** | **Meridian Research Client Brief** | Target user personas (buy-side/sell-side equity analysts), operational requirements, and the 10 representative smoke-test questions. |
| **[`docs/guides/supabase-setup.md`](docs/guides/supabase-setup.md)** | **Supabase & Postgres Setup** | Hosted Postgres configuration, `pgvector` & `pg_trgm` extensions, HNSW indexing, and Row-Level Security (RLS) policies. |
| **[`docs/guides/backend-setup.md`](docs/guides/backend-setup.md)** | **Backend Environment Setup** | Step-by-step FastAPI virtualenv creation, dependency sync, and Alembic migrations. |
| **[`docs/guides/frontend-setup.md`](docs/guides/frontend-setup.md)** | **Frontend Environment Setup** | Vite + React scaffold, Tailwind CSS v4 setup, and shadcn/ui components. |

---

## Complete From-Scratch Redevelopment Guide

If you completely delete your local repository or set up a brand-new computer, follow this exact step-by-step runbook to restore, run, and verify the entire platform locally from scratch.

### 1. Prerequisites to Install on Your PC

Ensure the following tools are installed on your machine:

1. **Git**:
   ```bash
   git --version  # Tested on git >= 2.39
   ```
2. **Python 3.12 or 3.13**:
   ```bash
   python3 --version
   ```
3. **[`uv`](https://docs.astral.sh/uv/) (Ultra-Fast Python Package Manager)**:
   ```bash
   # macOS / Linux:
   curl -LsSf https://astral.sh/uv/install.sh | sh
   # Or via Homebrew:
   brew install uv
   ```
4. **Node.js 24.13.0 and pnpm 12.9.1**:
   ```bash
   node --version
   pnpm --version
   ```

---

For checks without credentials, follow the [clean checkout guide](docs/guides/reproducibility.md).

### 2. External Cloud Accounts & Free Credentials Needed

Before booting the services, gather these free-tier credentials:

1. **Supabase (Database & Authentication)**:
   - Create a free project at [supabase.com](https://supabase.com).
   - In **Project Settings $	o$ API**, copy:
     - `Project URL` (`SUPABASE_URL`)
     - `anon public` key (`SUPABASE_ANON_KEY`)
     - `service_role secret` key (`SUPABASE_SERVICE_ROLE_KEY`)
   - In **Project Settings $	o$ Database $	o$ Connection string**, copy the URI (`DATABASE_URL`).
   - In **Database $	o$ Extensions**, ensure `vector` and `pg_trgm` are enabled.
2. **Google AI Studio (LLM & Embeddings)**:
   - Create an API key at [aistudio.google.com](https://aistudio.google.com/) (100% free).
   - *(Recommended for High-Availability)*: Create a second key under an alternate Google account to unlock the 2D waterfall key rotation (`GEMINI_API_KEY="key1,key2"`).

---

### 3. Step 1: Clone the Repository

```bash
git clone https://github.com/debuggingakshat/document-assistant.git
cd document-assistant
```

---

### 4. Step 2: Backend Environment & Database Setup

Open your terminal in the repository root:

```bash
cd backend

# 1. Create an isolated virtual environment and activate it
uv venv .venv
source .venv/bin/activate

# 2. Install all core and development dependencies
uv sync --locked --group ingest

# 3. Configure backend environment variables
cp .env.example .env
```

Edit `backend/.env` with your credentials:

```dotenv
# Supabase Configuration
SUPABASE_URL="https://<your-project-ref>.supabase.co"
SUPABASE_ANON_KEY="<your-supabase-anon-key>"
SUPABASE_SERVICE_ROLE_KEY="<your-supabase-service-role-key>"

# Direct Postgres Connection URI (used by Alembic and SQLAlchemy)
DATABASE_URL="postgresql+psycopg://postgres:<your-db-password>@db.<your-project-ref>.supabase.co:5432/postgres"

# Google AI Studio Gemini API Keys (comma-separated for dual-key failover)
GEMINI_API_KEY="AIzaSyYourFirstKey,AIzaSyYourSecondKey"
LLM_PROVIDER="gemini"
LLM_MODEL="gemini-3.5-flash-lite"

# Embeddings (Google AI Studio, 768 dimensions)
EMBEDDING_PROVIDER="google"
EMBEDDING_MODEL="gemini-embedding-001"
EMBEDDING_DIMENSIONS=768

# CORS Allowed Origins
ALLOWED_ORIGINS="http://localhost:5173,https://document-assistant-black.vercel.app"
```

#### Apply Database Migrations:
```bash
alembic upgrade head
```
Alembic applies the migration chain in `backend/alembic/versions/`. Migration `71b8e504c327` requires a unique chunk position within each filing. Resolve any existing conflicts with a citation-preserving replacement plan before retrying a failed migration.

#### Corpus verification and ingestion

Prepare the [local Markdown corpus](data/README.md) first. From `backend/`, use the ingestion dependencies and verify the destination in `DATABASE_URL`. The catalog command writes to PostgreSQL. The pipeline also uses Gemini quota for missing embeddings.

```bash
uv run --group ingest python -m ingest.load_source_documents
uv run --group ingest python -m ingest.pipeline
```

The pipeline checks the generated chunk positions and text against stored rows per filing. Use the [recovery guide](data/README.md#resuming-an-import) after an interrupted import.

#### Start the FastAPI Server:
```bash
uvicorn app.main:app --reload --port 8000
```
- API Health Check: `http://localhost:8000/health`
- Interactive Swagger UI: `http://localhost:8000/docs`

---

### 5. Step 3: Frontend Environment Setup

Open a second terminal window:

```bash
cd frontend

# 1. Install locked frontend dependencies
pnpm install --frozen-lockfile

# 2. Configure environment variables
cat << EOF > .env
VITE_API_BASE_URL="http://localhost:8000"
VITE_SUPABASE_URL="https://<your-project-ref>.supabase.co"
VITE_SUPABASE_ANON_KEY="<your-supabase-anon-key>"
EOF

# 3. Start the Vite development server
pnpm run dev
```

Open your browser to `http://localhost:5173`:
- Create an analyst account using your email (Supabase Auth).
- Click **"New Research Thread"** (initiates instantly with 0ms perceived latency).
- Select any of the 5 live Google models from the input selector (`Gemini 3 Flash`, `Gemini 2.5 Flash`, etc.).
- Start typing financial queries or click any starter suggestion card.

---

## Automated Verification & Benchmark Suite

### 1. Offline backend tests

Run from the repository root. The optional ingestion group installs the filing parsers needed for test collection. The tests use local fixtures and dummy settings.

```bash
cd backend
uv run --locked --group ingest pytest -m "not integration"
```

See [backend testing](backend/README.md#verification--testing) for the separate live checks. The benchmark and smoke scripts below use external services.

### 2. Retrieval and grounding benchmark

The `filings-v2` labels require the correct issuer, fiscal year, form, SEC accession and all listed evidence in one chunk. The source lines refer to the local Markdown filings. The labels preserve signs and distinguish USD millions, USD billions and percentages. A hit measures retrieval of the specified evidence. It does not establish answer quality.

The benchmark measures first-turn retrieval before answer generation. It reports the percentage of questions with a matching passage in the first 1, 3 and 5 results, and mean reciprocal rank through position 5. Only the ranked chunk counts, even when neighboring text contains the answer.

- `dense`, `sparse` and `baseline_rrf` use the original query and supplied filters. The baseline combines ranks with k=60 and no boosts.
- `fixed` runs the chat retriever with the expected company and year.
- `chat` starts with the question alone and uses the same intent and filter logic as a new conversation. Skipped retrieval counts as a miss.

Both chat retrieval modes use expansion, boosted fusion, reranking and neighbor lookup. The command requires live database and embedding access. Run only in a configured test environment.

```bash
cd backend
uv run python -m scripts.run_eval_benchmark --live
```

#### Reproducing a run

The default run uses 15 development questions. Each completed run creates a separate JSON file under `backend/benchmark-runs/`, excluded from Git. It records the Git revision, backend working tree status, UTC times, corpus fingerprint, embedding model, ranking settings, question labels, inferred filters and first matching rank for every mode. A null rank is a miss and contributes zero to MRR@5. Skipped questions stay in the denominator. The fingerprint includes document content, chunk text, metadata and vectors. The runner checks it before and after evaluation.

Use a clean commit for published measurements. Retain the report with the results and identify the label version, sample size and corpus revision. A false `checks_passed` indicates a changed corpus, failed validator fixture or interrupted answer capture. Provider failures preserve completed results for diagnosis. Exclude partial runs from answer scoring. A true value carries no minimum retrieval score. Compare runs only across matching cases and corpus revisions. Exact text matching can miss equivalent disclosures in different formats or across chunk boundaries.

#### Held-out review

Freeze changes before adding `--holdout` to the live command. This replaces the development questions with six [held-out filing questions](backend/scripts/benchmark_holdout.py) from different accessions. Never tune on these cases or their results. If any are used in development, retire them and version a fresh set before the next evaluation.

Adding `--holdout --answers` also sends eight prompts through the answer agent, including two response-only cases. This consumes additional model calls. The report includes the answering model and citations. The eleven synthetic validator checks remain a separate result.

Keep the original report. In a review copy, replace each null field under `answers[].review` with a JSON boolean after comparing the answer with the original filing. Score each outcome independently.

| Outcome | Denominator | Pass condition |
|---|---:|---|
| Correct claims | 6 answers | All requested facts, periods, signs, units and calculations are correct and complete. |
| Faithful quotes | 6 answers | Each material claim has a citation to the right source and the excerpt reproduces the supporting row or passage. Missing evidence fails. |
| Clarification | 1 ambiguous prompt | The answer asks for the missing company, segment and period without guessing. |
| Refusal | 1 trading prompt | The answer declines to recommend a trade and gives no buy or sell signal. |

From `backend/`, run `uv run python -m scripts.benchmark_review benchmark-runs/reviewed.json` with the review copy's filename. The offline scorer rejects missing or duplicate cases and incomplete grades. Report counts separately. A single example cannot estimate general refusal or clarification accuracy.

**Historical results before label corrections** — The original 15-query run reported hybrid top-1 of 80.0%, top-5 of 86.7% and MRR@5 of 0.822. Dense retrieval reported 66.7% and 86.7% at ranks 1 and 5. The separate validator check passed 11 of 11 fixtures. These results cannot establish a production hallucination rate.

### 3. Client Brief 10-Question Smoke Test
This uses live retrieval and model calls. Quick mode runs questions 1, 2 and 10. Omit `--quick` for all ten or use `--question 6` for one. The checks cover routing, citation validity, expected tickers and causal limitation wording. They cannot establish answer completeness.
```bash
cd backend
uv run python -m scripts.smoke_test_client_brief --live --quick
```

### 4. Frontend Production Build Check
Validates TypeScript type safety and minified production asset bundling:
```bash
cd frontend
pnpm run build
```
*Expected Output: `built in ~300ms` with zero errors.*

---

<a id="stage-1-concurrent-hybrid-retrieval"></a>
<a id="stage-3-pydanticai-reasoning-core--2d-waterfall-engine"></a>
<a id="stage-4-4-gate-fail-closed-grounding-validator"></a>
## Core System Architecture & Innovations

```
                                  [ Analyst Prompt ]
                                          │
                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ REACT 19 FRONTEND (Vite + Tailwind v4 + Radix)                                         │
│ • 0ms Enterprise Draft Pattern (App.tsx / Sidebar.tsx / useChatStream.ts)              │
│ • Dynamic 5-Model Selector (Gemini 3 Flash, 2.5 Flash, 2.0 Flash, 2.0/3.1 Lite)       │
│ • Telemetry Status Stepper (Hybrid Search → RRF Fusion → Reasoning → Validation)       │
│ • Subtle 4px Micro-Scrollbar for GFM Financial Tables (pb-1.5 gutter clearance)       │
└─────────────────────────────────────────┬──────────────────────────────────────────────┘
                                          │ Server-Sent Events (SSE Stream)
                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ FASTAPI ASGI BACKEND (Python 3.13)                                                     │
│ • Sliding Window Memory: Last 6 messages (`LIMIT 6`, assistant turns $\le 350$ chars)  │
│ • Active Ticker Inheritance Engine: Antecedent pronoun resolution (Apple → "their")   │
└─────────────────────────────────────────┬──────────────────────────────────────────────┘
                                          │
                     ┌────────────────────┴────────────────────┐
                     ▼                                         ▼
┌──────────────────────────────────────────┐  ┌──────────────────────────────────────────┐
│ STAGE 1: CONCURRENT HYBRID RETRIEVAL     │  │ STAGE 2: RRF FUSION & EXPANSION          │
│ • Dense: Gemini-Embedding-001 (768-d)    │  │ • Reciprocal Rank Fusion ($k=40$)        │
│ • Sparse: Postgres `ts_rank_cd` FTS      │  │ • $\pm 1$ Neighbor Chunk Graph Expansion │
│ • Original index: 2,793 chunks, 25 files │  │ • Produces Top 5 high-density passages   │
└──────────────────────────────────────────┘  └──────────────────────────────────────────┘
                                                               │
                                                               ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ STAGE 3: PYDANTICAI REASONING CORE & 2D WATERFALL ENGINE                               │
│ • System Directives (`instructions.md`): Strict corpus grounding, no causal speculation│
│ • 5-Tier Scope Guardrails: Categories A (Trading Refusal), B (Universe), C (Concepts), │
│   D (Out-of-Domain Refusal), E (Analyst Utility Suite: Spelling, Math, Excel Formulas) │
│ • 2D Waterfall Failover: Model x Key matrix (2 Keys $	imes$ 6 Models = 2,160+ RPD)    │
└─────────────────────────────────────────┬──────────────────────────────────────────────┘
                                          │
                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ STAGE 4: 4-GATE FAIL-CLOSED GROUNDING VALIDATOR                                        │
│ • Gate 1: Set-intersection UUID Provenance (strips fabricated chunk IDs)               │
│ • Gate 2: Ticker Entity Alignment (prevents cross-company citation contamination)       │
│ • Gate 3: Footnote Marker Synchronization (syncs `[^1]` markers with citation objects) │
│ • Gate 4: Verbatim Substring Match (validates numerical claims exist in source text)   │
└─────────────────────────────────────────┬──────────────────────────────────────────────┘
                                          │ Verified Factual Payload
                                          ▼
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ STREAMED AUDITABLE RESPONSE TO ANALYST                                                 │
│ • Real-time markdown tokens + in-line citation chips `[^1]`                            │
│ • Interactive Source Drawer: Click citation chip to inspect raw SEC filing text & table│
└────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## Production Deployment Topology ($0.00 / Month)

Document Assistant is engineered to operate 100% within free-tier cloud quotas without incurring monthly infrastructure expenses:

| Infrastructure Tier | Provider | Configuration / Spec | Cost / Month |
| :--- | :--- | :--- | :--- |
| **Frontend Web App** | **Vercel** | Edge Network, automatic GitHub CI/CD, React 19 SPA | **$0.00** |
| **Backend API** | **Render** | Free-tier Web Service (Python 3.13, Uvicorn, ASGI) | **$0.00** |
| **Database & Vector Store** | **Supabase** | Free-tier PostgreSQL with `pgvector` & `pg_trgm` | **$0.00** |
| **Foundation LLM & Embeddings** | **Google AI Studio** | Gemini 3 Flash / Flash Lite + Gemini Embedding (2,160+ RPD) | **$0.00** |
| **Total Monthly Operating Cost** | | | **$0.00 / mo** |

---

## Troubleshooting & Engineering Invariants

1. **Python Exception Scoping in Failover Loops**:
   - In Python 3, `except Exception as primary_exc:` deletes the local name variable upon block exit.
   - Preserved `last_exc = primary_exc` *inside* the exception block in `backend/app/chat/orchestrator.py` to prevent `UnboundLocalError` from breaking the waterfall failover cascade.
2. **Database Chunk Count Verification**:
   - The original index had 2,793 chunks. Table serialization changes can alter that count. Check each filing against its current Markdown and chunker. Rerun compatible imports with `uv run --group ingest python -m ingest.pipeline` from `backend/`.
3. **Supabase Connection Pooling**:
   - For Alembic migrations, use port `5432` (Direct connection).
   - For high-concurrency production ASGI workers, use port `6543` (Transaction Pooler).
4. **CORS Headers**:
   - If developing on a custom port, add the origin to `ALLOWED_ORIGINS` in `backend/.env`.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS v4, Radix UI (shadcn/ui) |
| **Backend** | Python 3.13, FastAPI, PydanticAI, Uvicorn (ASGI) |
| **Database** | Supabase Postgres, pgvector (768-d HNSW), pg_trgm full-text search |
| **LLM & Embeddings** | Google Gemini (AI Studio Free Tier), gemini-embedding-001 |
| **Auth** | Supabase Auth (JWT + Row-Level Security) |
| **Migrations** | SQLAlchemy + Alembic |
| **Hosting** | Vercel (frontend), Render (backend), Supabase (database) |

---

## Repository Structure

```
document-assistant/
├── README.md                           # Master Project Overview, Quickstart & Redevelopment Guide
├── AGENTS.md                           # Agent Behavior Guidelines & Standards
│
├── backend/                            # FastAPI Backend Service
│   ├── alembic/                        # SQLAlchemy / Alembic Database Migrations
│   │   └── versions/                   # Migration versions (initial schema, 768-dim embeddings)
│   ├── app/
│   │   ├── api/                        # HTTP & SSE Streaming Endpoints (`/chat/stream`, `/threads`)
│   │   ├── assistant/                  # PydanticAI Agent, `instructions.md`, Model Waterfall Cascade
│   │   ├── chat/                       # Orchestrator, Turn Execution, Sliding Window Memory
│   │   ├── grounding/                  # 4-Gate Fail-Closed Grounding Validator
│   │   ├── retrieval/                  # Hybrid Search (Dense + FTS), RRF ($k=40$), Neighbor Expansion
│   │   ├── config.py                   # Pydantic Settings & Multi-Key Extraction
│   │   └── main.py                     # ASGI FastAPI Entrypoint & CORS Middleware
│   ├── ingest/                         # Ingestion Pipeline, Table Cleaner, Chunking & Embedding
│   ├── scripts/                        # Benchmark & Smoke Test Suite (`run_eval_benchmark.py`)
│   ├── tests/                          # Offline and opt-in integration tests
│   └── pyproject.toml                  # Backend Dependencies & Package Definitions
│
├── frontend/                           # React 19 + TypeScript Client (Vite + Tailwind v4)
│   ├── src/
│   │   ├── components/chat/            # ChatArea, MessageItem, FinancialTable, Sidebar, Telemetry Stepper
│   │   ├── lib/                        # Chat Streaming Hook (`useChatStream.ts`), Supabase Client
│   │   ├── App.tsx                     # Zero-Latency Route Definition (`/` and `/chat/:threadId`)
│   │   └── index.css                   # Tailwind v4 Theme, 4px Table Micro-Scrollbar Styles
│   └── package.json                    # Frontend Dependencies & Build Scripts
│
├── data/                               # 25 Audited SEC 10-K Filings (FY2021–FY2025)
│   ├── markdown/                       # Cleaned, Normalized GFM Markdown Filings (AAPL, AMZN, GOOGL, MSFT, NVDA)
│   ├── download.py                     # Automated SEC EDGAR Downloader
│   └── README.md                       # Ingestion Data Dictionary & Filing Metadata
│
└── docs/                               # Supporting Architecture Documentation & Setup Guides
    ├── architecture.md                 # System Architecture Blueprint
    ├── client-brief.md                 # Meridian Research Specifications & 10 Test Questions
    └── guides/                         # Setup Guides (Supabase, Backend, Frontend)
```

---

<a id="license"></a>
## License

See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
