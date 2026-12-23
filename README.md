<p align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/meridian-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="frontend/public/meridian-logo-light.png">
    <img alt="Meridian Research" src="frontend/public/meridian-logo-dark.png" height="46">
  </picture>
</p>

# Meridian Research Document Assistant

Ask questions about SEC 10-K filings and open the cited passages to check the figures. The assistant combines PostgreSQL full-text search and pgvector similarity search with Gemini and citation checks.

<p align="left">
  <a href="https://document-assistant-black.vercel.app"><img src="https://img.shields.io/badge/demo-open-000000?style=flat-square&logo=vercel&logoColor=white" alt="Open demo" /></a>
  <a href="#complete-from-scratch-redevelopment-guide"><img src="https://img.shields.io/badge/quickstart-setup%20guide-orange?style=flat-square" alt="Quickstart" /></a>
  <a href="https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml"><img src="https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI on main" /></a>

  <a href="#tech-stack"><img src="https://img.shields.io/badge/stack-FastAPI%20%2B%20React%20%2B%20Supabase-informational?style=flat-square" alt="Tech Stack" /></a>
  <a href="#documentation"><img src="https://img.shields.io/badge/docs-project%20guides-blue?style=flat-square" alt="Documentation" /></a>
</p>

---

## Retrieval benchmark

The [filing catalog](data/filings.json) lists 25 annual reports for Apple, Amazon, Alphabet, Microsoft and Nvidia across FY2021–FY2025. The following historical runs used the same index of 2,793 embedded chunks. Each question started a new conversation without supplied company or year filters.

| Question set | Revision | First result | Top three | Top five | MRR@5 |
| --- | --- | ---: | ---: | ---: | ---: |
| [Development](backend/scripts/benchmark_labels.py) | [96034ba](https://github.com/debuggingakshat/document-assistant/commit/96034ba) | 8/15 | 13/15 | 14/15 | 0.713 |
| [Held out](backend/scripts/benchmark_holdout.py) | [17bdc0f](https://github.com/debuggingakshat/document-assistant/commit/17bdc0f) | 4/6 | 5/6 | 5/6 | 0.750 |

A hit means a retrieved passage contained the labeled evidence. The development set missed Amazon property purchases in the top five. The held-out retrieval completed, but a provider error stopped answer collection after one response. **Answer accuracy remains unscored.** These small samples describe earlier revisions. Check important figures, units and dates against the filing.

See [how to reproduce the evaluation](#reproducing-a-run) for scoring and limitations.

## Documentation

Start with the [client brief](docs/client-brief.md) for the research questions and the [architecture guide](docs/architecture.md) for the original design. The service guides cover setup and implementation.

| Reference Document | Section / Focus | Key Concepts Covered |
| :--- | :--- | :--- |
| **[`backend/app/assistant/instructions.md`](backend/app/assistant/instructions.md)** | **Core Agent Compliance & Prompt Directives** | 5-Tier Scope Guardrails (Categories A–E), mandatory in-line citation contracts, dynamic thread onboarding, and anti-repetition conversational dynamics. |
| **[`backend/app/assistant/README.md`](backend/app/assistant/README.md)** | **PydanticAI Reasoning Engine** | Structured output schemas (`GroundedAnswer`), runtime tool execution (`search_filings`, `read_chunk`), and the bounded model retries. |
| **[`backend/app/retrieval/README.md`](backend/app/retrieval/README.md)** | **Hybrid Retrieval Engine** | Dense vector search (`gemini-embedding-001` 768-d), Sparse full-text search (`ts_rank_cd`), RRF ($k=40$), query expansion, and neighbor chunk fusion. |
| **[`backend/app/grounding/README.md`](backend/app/grounding/README.md)** | **Citation checks** | Gate 1 (UUID Provenance), Gate 2 (Ticker Integrity), Gate 3 (Footnote Sync), and Gate 4 (Verbatim Substring Matching). |
| **[`backend/README.md`](backend/README.md)** | **FastAPI Backend Service** | Async ASGI streaming protocol, line-delimited chat events, Alembic database migrations, and Supabase service-role authentication. |
| **[`frontend/README.md`](frontend/README.md)** | **React 19 + TypeScript Client** | Local drafts, financial tables, pipeline status updates, rotating starter library, and citation inspection sheets. |
| **[`data/README.md`](data/README.md)** | **SEC EDGAR Ingestion Pipeline** | SEC EDGAR automated retrieval, HTML table normalization, Docling conversion, and resumable chunk ingestion. |
| **[`docs/architecture.md`](docs/architecture.md)** | **System Architectural Specification** | Topological request-response flow diagrams, database schemas, and streaming contracts. |
| **[`docs/client-brief.md`](docs/client-brief.md)** | **Meridian Research Client Brief** | Target user personas (buy-side/sell-side equity analysts), operational requirements, and the 10 representative smoke-test questions. |
| **[`docs/guides/supabase-setup.md`](docs/guides/supabase-setup.md)** | **Supabase & Postgres Setup** | Hosted Postgres configuration, `pgvector` & `pg_trgm` extensions, HNSW indexing, and Row-Level Security (RLS) policies. |
| **[`docs/guides/backend-setup.md`](docs/guides/backend-setup.md)** | **Backend Environment Setup** | Step-by-step FastAPI virtualenv creation, dependency sync, and Alembic migrations. |
| **[`docs/guides/frontend-setup.md`](docs/guides/frontend-setup.md)** | **Frontend Environment Setup** | Locked install, local development and build checks. |

---

## Complete From-Scratch Redevelopment Guide

Use these steps to set up a new checkout. The repository includes a filing catalog. Download and convert the filings separately to populate your own database.

### 1. Prerequisites to Install on Your PC

Ensure the following tools are installed on your machine:

1. **Git**:
   ```bash
   git --version
   ```
2. **Python 3.13.16**:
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

### 2. External services

Before booting the services, gather these credentials:

1. **Supabase (Database & Authentication)**:
   - Create a project at [supabase.com](https://supabase.com).
   - In **Project Settings → API**, copy:
     - `Project URL` (`SUPABASE_URL`)
     - `anon public` key (`SUPABASE_ANON_KEY`)
     - `service_role secret` key (`SUPABASE_SERVICE_ROLE_KEY`)
   - In **Project Settings → Database → Connection string**, copy the URI (`DATABASE_URL`).
   - In **Database → Extensions**, ensure `vector` and `pg_trgm` are enabled.
2. **Google AI Studio (LLM & Embeddings)**:
   - Create a key in [Google AI Studio](https://aistudio.google.com/). Check the model quotas and billing settings for your project.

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

# Google AI Studio Gemini API key
GEMINI_API_KEY="<your-gemini-key>"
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
- Click **New Research Thread** to open a draft. The first submission starts the server request.
- Use the default model or choose another available option. Availability depends on the provider.
- Enter a financial question or select a starter suggestion.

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

The [reported results](#retrieval-benchmark) use corpus fingerprint `4a1df84b5c1c9224c91f21b7e7e0c019e41e1b2378bbf854aaeb868685d9c250`. First matching ranks in case order, with a dash for a top-five miss, were `1 1 5 1 2 - 2 1 1 1 1 2 1 2 2` for filings-v2 and `1 2 1 1 1 -` for holdout-v1. MRR@5 averages reciprocal ranks with zero for misses. Earlier keyword-only labels and incorrect segment totals made the original benchmark unsuitable for comparison.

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
The build writes static assets and third-party notices to `frontend/dist/`.

## How a filing answer reaches the reader

1. The React client displays the submitted question while FastAPI loads recent conversation context. The router decides whether the question needs filings. A general finance definition can skip retrieval.
2. For filing questions, keyword search helps find exact terms and vector search helps find related wording. [Reciprocal rank fusion](backend/app/retrieval/fusion.py) combines their rankings with k=40. The retriever reranks candidates and loads neighboring text for context.
3. The [agent](backend/app/assistant/agent.py) drafts a structured response. The [validator](backend/app/grounding/validator.py) checks citation markers, source identities and supporting excerpts. A failed check withholds the draft. A matching quotation can still be misinterpreted.
4. The client receives progress events during processing. The server saves the result before sending answer text in chunks. Open a citation to inspect its excerpt and surrounding context.

## Deployment and limits

Vercel serves the frontend, Render runs FastAPI, Supabase provides authentication and PostgreSQL, and Google supplies generation and embeddings. A cold start can delay the first request. One question can trigger multiple provider calls for retrieval, generation and a thread title. Rate limits, provider availability and plan pricing affect capacity and cost. During evaluation, rate limits and temporary service failures interrupted requests.

## Troubleshooting

- Check the backend health and readiness endpoints using the [operations guide](backend/README.md#operations). A healthy process can still encounter a provider error.
- Use a direct or session database connection for migrations. Check the corpus against the [ingestion guide](data/README.md) after changing table parsing or chunking.
- If the frontend runs on another port, add the exact origin to `ALLOWED_ORIGINS` in `backend/.env`.

---

## Tech Stack

| Layer | Technology |
| :--- | :--- |
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS v4, Radix UI (shadcn/ui) |
| **Backend** | Python 3.13, FastAPI, PydanticAI, Uvicorn (ASGI) |
| **Database** | Supabase Postgres, pgvector (768-d HNSW), PostgreSQL full-text search |
| **LLM & Embeddings** | Google Gemini, gemini-embedding-001 |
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
│   │   ├── api/                        # HTTP & Chat Streaming Endpoints (`/chat/stream`, `/threads`)
│   │   ├── assistant/                  # PydanticAI Agent, `instructions.md`, Model selection
│   │   ├── chat/                       # Orchestrator, Turn Execution, Sliding Window Memory
│   │   ├── grounding/                  # Citation validator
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
│   │   ├── App.tsx                     # Client routes (`/` and `/chat/:threadId`)
│   │   └── index.css                   # Tailwind v4 Theme, 4px Table Micro-Scrollbar Styles
│   └── package.json                    # Frontend Dependencies & Build Scripts
│
├── data/                               # Catalog of 25 SEC 10-K filings (FY2021–FY2025)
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
