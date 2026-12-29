<p align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/meridian-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="frontend/public/meridian-logo-light.png">
    <img alt="Meridian Research" src="frontend/public/meridian-logo-dark.png" height="46">
  </picture>
</p>

# Meridian Research Document Assistant

Ask a question about an annual report, compare disclosures across years and open each citation to inspect the underlying SEC filing.

[![Open the demo](https://img.shields.io/badge/Open%20the%20demo-238636?style=flat)](https://document-assistant-black.vercel.app)
[![Benchmarks](https://img.shields.io/badge/Benchmarks-0969DA?style=flat)](#evaluation)
[![Walkthrough](https://img.shields.io/badge/Walkthrough-6E40C9?style=flat)](#product-demonstration)
[![Architecture](https://img.shields.io/badge/Architecture-0E7490?style=flat)](#system-architecture)
[![Run locally](https://img.shields.io/badge/Run%20locally-40566D?style=flat)](#run-locally)
[![Documentation](https://img.shields.io/badge/Documentation-545D68?style=flat)](#further-reading)

The [collection](data/filings.json) covers **25 Form 10-K filings** from Apple, Amazon, Alphabet, Microsoft and NVIDIA for fiscal years **2021–2025**. The repository includes a chat application and a separate offline search engine. They share a filing corpus and use different ranking pipelines.

## Evaluation

### Retrieval quality

**Meridian found the required evidence in the first five results for 48 of 50 questions.** It ranked the evidence first 34 times, compared with 22 for BM25. These results measure [offline search](backend/scripts/filing_search.py). The hosted demo uses hybrid retrieval. See [known limitations](#known-limitations) for answer quality.

| Search method | Hit@1 | Hit@3 | Hit@5 | MRR@5 |
| :--- | ---: | ---: | ---: | ---: |
| **Meridian** | **68%** | **94%** | **96%** | **0.8073** |
| BM25 | 44% | 78% | 90% | 0.6137 |
| TF-IDF cosine | 46% | 68% | 78% | 0.5717 |
| Original lexical baseline | 38% | 74% | 88% | 0.5620 |
| MiniLM-L6 cross-encoder | 20% | 46% | 68% | 0.3733 |

All five methods searched the same **2,807 passages** with the same company and year routing. Hit@k counts a question when a single passage from the correct filing contains all required evidence terms within the first *k* results. MRR@5 averages the reciprocal of the first matching rank, with zero for a miss.

The largest gain over BM25 came at rank one (**+24 percentage points**). By rank five the gap narrowed to **+6 points**, or three additional questions. Ten of the twelve net first-place gains came from financial questions.

The 50-question labels are private, so the [public benchmark tools](docs/guides/retrieval-benchmark.md#public-evaluation-tools) cannot reproduce this comparison.

<details>
<summary>Question selection, overlap and missed evidence</summary>

The project author locked the search code and corpus, wrote two questions per filing, then froze the questions and labels before scoring. The set includes 35 financial questions and 15 narrative questions. Each question concerns one company. A single question changes a hit rate by two percentage points.

Nine questions shared figures or passages with earlier evaluation material. All nine count in the table. On the other 41 questions, Meridian recorded 27 first hits, 39 through three and 40 through five. This sensitivity check uses the same sample.

Meridian missed Amazon’s International operating result and Microsoft’s change in unearned revenue through rank five. MiniLM ranked the Amazon passage first and BM25 ranked the Microsoft passage third. Exact matching can also miss equivalent wording or evidence spread across passages.

</details>

### Local search efficiency

| Search method | Median | p95 | Peak process memory |
| :--- | ---: | ---: | ---: |
| Meridian | 7.631 ms | 8.963 ms | 211.27 MiB |
| **BM25** | **0.562 ms** | **0.737 ms** | **184.72 MiB** |
| TF-IDF cosine | 3.292 ms | 3.813 ms | 184.73 MiB |
| Original lexical baseline | 2.354 ms | 2.759 ms | 210.86 MiB |
| MiniLM-L6 cross-encoder | 21.173 s | 23.723 s | 781.75 MiB |

BM25 was fastest. Meridian added about 7 ms per median search and used 26.55 MiB more peak memory. Each method ran one warm, serial pass on an Apple silicon Mac. Timings exclude startup, networking and generation. Memory includes the runtime and corpus. MiniLM-L6 scored every eligible passage on CPU. GPU inference or reranking a short candidate list would be a different experiment.

## Product demonstration

<!-- MERIDIAN_DEMO_VIDEO
Replace this comment with the finished walkthrough. See docs/media/README.md.
-->

### Try a filing question

[Open the demo](https://document-assistant-black.vercel.app), sign in with email and try this question.

> What were Apple’s iPhone net sales in fiscal 2024?

Open the citation and check the **Products and Services Performance** table in [Apple’s FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm). The same row contains two similar figures. The column heading determines which one answers the question.

| Product | FY2024 | FY2023 | Units |
| :--- | ---: | ---: | :--- |
| iPhone | **201,183** | 200,583 | USD millions |

## System architecture

### From Enter to a cited answer

When you press Enter, React sends the question and Supabase session token to FastAPI. The server verifies the token and thread ownership, then loads recent messages to interpret follow-ups. Progress events update the interface during retrieval and generation. The server validates and saves the result **before streaming the final answer text**.

```mermaid
flowchart TD
    UI["React<br/>Ask a question"] --> API["FastAPI<br/>POST<br/>/chat/stream"]
    API --> Auth{"Access allowed?"}
    Auth -->|No| Deny["Reject request"]
    Auth -->|Yes| Route{"Question type?"}
    Route -->|Filing research| Plan["Find company<br/>and period"]
    Route -->|Other requests| Agent
    Route -->|Local reply| Reply["Clarification<br/>or trading<br/>advice refusal"]

    subgraph Search[" "]
        Plan --> Query["Hybrid search<br/>with optional<br/>filters"]
        Query --> Embed["Gemini query<br/>embedding"]
        Embed --> Dense["pgvector<br/>similarity"]
        Query --> Sparse["Full-text search"]
        Dense --> Fusion["Reciprocal<br/>rank fusion"]
        Sparse --> Fusion
        Fusion --> Rank["Rerank results<br/>and select<br/>context"]
    end

    Rank --> Agent["PydanticAI<br/>Gemini"]
    Agent -->|Follow-up search| Query
    Agent --> Draft{"Revise filing<br/>draft?"}
    Draft -->|Once| Agent
    Draft -->|No| Check{"Response valid?"}
    Agent -->|Non-filing draft| Check
    Reply --> Check
    Agent -->|Failure| Retry{"Recover?"}
    Retry --> Switch["Retry or<br/>switch model"]
    Switch --> Agent
    Retry -->|Verified subset| Check
    Retry -->|Exhausted| Error["End stream<br/>with error"]
    Check -->|Yes| Answer["Complete or<br/>partial reply"]
    Check -->|No| Notice["Withholding<br/>notice"]
    Answer --> Save["Save turn and<br/>any verified<br/>citations"]
    Notice --> Save
    Save --> Stream["Stream text<br/>and any<br/>citations"]
    Stream -->|With citations| Inspect["Inspect filing<br/>context<br/>in React"]
```

The local [orchestrator](backend/app/chat/orchestrator.py) can ask for clarification or decline trading advice requests directly. Gemini handles general finance questions, analyst tasks, greetings and other refusals without filing search. Every reply passes through validation before the [chat route](backend/app/api/chat.py) streams it.

For filing questions, the [agent](backend/app/assistant/agent.py) can call the retriever directly with a new query and optional company and year filters. The **75-second budget** covers up to two model attempts and up to two follow-up searches in total. Each attempt can make several model requests. Initial retrieval and saving the turn happen outside that budget.

## Retrieval engine

The **chat retriever** runs full-text and vector searches in parallel on Supabase Postgres. [Reciprocal rank fusion](backend/app/retrieval/fusion.py) combines their rankings with `k = 40`. The [reranker](backend/app/retrieval/reranker.py) examines financial rows, dates and units. On a separate 26-question evaluation using live candidates, the revised reranker moved first hits from 10 to 12. Top-five hits stayed at 20. See the [matched retrieval study](docs/guides/retrieval-benchmark.md).

The **offline engine** produced the five-method comparison above. It scores every eligible passage in a routed filing. A question about operating income benefits from matching the row label and year, while a risk disclosure benefits from nearby terms in prose.

```mermaid
flowchart TD
    Q["Question"] --> Route["Infer company,<br/>fiscal year<br/>and intent"]
    Corpus[("25 filings<br/>2,807 passages")] --> Pool["Select eligible<br/>passages"]
    Route --> Pool
    Pool --> Base["Score terms,<br/>headings,<br/>phrases and<br/>proximity"]
    Base --> Type{"Question type"}
    Type -->|Financial| Rows["Match row<br/>labels, period<br/>and % units"]
    Type -->|Narrative| Prose["Downweight<br/>dense tables"]
    Type -->|Growth| Growth["Boost matching<br/>growth terms"]
    Rows --> Rank["Rank passages<br/>and return<br/>up to five"]
    Prose --> Rank
    Growth --> Rank
    Rank -.-> Eval["Evaluation only<br/>Match ranked<br/>passages with<br/>frozen labels"]
```

## Grounding and answer verification

The [agent](backend/app/assistant/agent.py) returns structured claims and source references. The [validator](backend/app/grounding/validator.py) checks citation identifiers, filing ownership, exact excerpts and numerical support. [Coverage checks](backend/app/assistant/coverage.py) look for missing periods, issuers and requested measures. A correction can repair the draft. Remaining gaps can produce a partial answer or a withholding notice.

The experimental backend also tests deterministic calculations, application-assigned source identifiers and recovery of independently supported claims. These controls still miss some unsupported interpretations.

## Technology stack

| Layer | Implementation |
| :--- | :--- |
| Web client | React, TypeScript, Vite, Vercel |
| API and orchestration | Python, FastAPI, PydanticAI, Render |
| Identity and storage | Supabase Auth, PostgreSQL, SQLAlchemy, Alembic |
| Retrieval | pgvector, PostgreSQL full-text search, rank fusion, financial reranking |
| Models | Gemini generation and embeddings |
| Verification | pytest, GitHub Actions |

## Known limitations

- **Answer quality.** Most answers in [manual review](docs/guides/answer-acceptance.md) fell short of a complete, supported response. Even accurate quotes can refer to the wrong fiscal year.
- **Scope.** The application covers a fixed annual filing collection. Quarterly reports, uploaded documents and live prices are outside its scope.
- **Financial tables.** Headers, scales and subtotals can be lost or incorrectly associated during extraction. Verify material figures against the original filing.
- **Comparisons.** A company-wide statement may be insufficient for a segment-specific claim. A missing excerpt cannot establish that a risk disappeared.
- **Availability.** Render may need time to wake. Model quotas, provider errors and timeouts can interrupt a request.

## Run locally

Use Git, Python 3.13.16, uv 0.12.23, Node.js 24.13.0 and pnpm 12.9.1 for the tested setup. To run tests without accounts, credentials or a corpus, follow the [clean checkout guide](docs/guides/reproducibility.md).

### Install dependencies

Run each command block from the repository root unless it starts with the clone command. These instructions assume a new checkout.

```bash
git clone https://github.com/debuggingakshat/document-assistant.git
cd document-assistant
(cd backend && uv sync --locked --group ingest)
(cd frontend && pnpm install --frozen-lockfile)
cp backend/.env.example backend/.env
cp frontend/.env.example frontend/.env
```

### Configure the services

Use a separate Supabase project with email sign-in, PostgreSQL and the `vector` and `pg_trgm` extensions. Obtain a Google AI Studio key for Gemini generation and embeddings.

- In **backend/.env**, fill in the [backend template](backend/.env.example) with `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `DATABASE_URL` and `GEMINI_API_KEY`. Use a direct or session connection with the `postgresql+psycopg://` scheme. Set `ALLOWED_ORIGINS=http://localhost:5173`. Keep the example model settings, including 768-dimensional embeddings.
- In **frontend/.env**, use the [frontend template](frontend/.env.example) with the same project’s public URL and anonymous key in `VITE_SUPABASE_URL` and `VITE_SUPABASE_ANON_KEY`. Set `VITE_API_BASE_URL=http://localhost:8000`. All `VITE_` values are visible to browser users. Keep the database URL, service role and Gemini keys on the server.

### Prepare the filings

The checkout includes only the catalog and checksums. Set `SEC_USER_AGENT` in your shell to your name followed by a space and a real contact email. Download and convert all 25 filings before importing them.

```bash
uv run data/download.py --user-agent "${SEC_USER_AGENT:?Set your name and contact email}"
uv run --project backend --locked --group ingest python data/convert_to_markdown.py
```

Confirm the destination in `backend/.env` before proceeding. These commands migrate the database and write the catalog, chunks and embeddings. Creating embeddings consumes Gemini quota. For existing data or an interrupted import, see [resuming an import](data/README.md#resuming-an-import).

```bash
cd backend
uv run --locked --group ingest alembic upgrade head
uv run --locked --group ingest python -m ingest.load_source_documents
uv run --locked --group ingest python -m ingest.pipeline
```

### Start the app

In one terminal, start the API and check `http://localhost:8000/health`. See [operations](backend/README.md#operations) for readiness checks.

```bash
cd backend
uv run --locked --group ingest uvicorn app.main:app --reload --port 8000
```

In another terminal, start Vite and open `http://localhost:5173`. If the port changes, update the allowed origin and restart the API.

```bash
cd frontend
pnpm dev
```

### Run offline search

After preparing the Markdown filings, [build the local index](backend/scripts/search_local_filings.py) once using a new filename. The search runs without database or embedding requests.

```bash
cd backend
uv run --locked --group ingest python -m scripts.search_local_filings /tmp/meridian-index.json --build
uv run --locked --group ingest python -m scripts.search_local_filings /tmp/meridian-index.json --query "What were Apple's iPhone net sales in fiscal 2024?"
```

## Repository structure

| Directory | Contents |
| :--- | :--- |
| [frontend/](frontend/README.md) | Chat interface, authentication and citation viewer |
| [backend/app/](backend/README.md) | API, retrieval, generation, validation and persistence |
| [backend/ingest/](backend/ingest/chunker.py) | Filing preparation, chunking and indexing |
| [backend/scripts/](backend/scripts/run_eval_benchmark.py) | Search and evaluation commands |
| [data/](data/README.md) | Filing catalog, download and conversion tools |
| [docs/](docs/architecture.md) | Architecture, research and operations guides |

## Further reading

- [System architecture and request flow](docs/architecture.md)
- [Retrieval study and scoring methodology](docs/guides/retrieval-benchmark.md)
- [Answer acceptance and manual review](docs/guides/answer-acceptance.md)
- [Clean checkout and offline tests](docs/guides/reproducibility.md)
- [Deployment and release checks](docs/guides/deployment.md)
- [Client brief and sample questions](docs/client-brief.md)
- [Backend](backend/README.md) and [frontend](frontend/README.md)
- [Filing preparation](data/README.md), [retrieval](backend/app/retrieval/README.md) and [citation checks](backend/app/grounding/README.md)

## License

See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
