<p align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/meridian-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="frontend/public/meridian-logo-light.png">
    <img alt="Meridian Research" src="frontend/public/meridian-logo-dark.png" height="46">
  </picture>
</p>

# Meridian Research Document Assistant

Ask a question about an annual report, compare disclosures across years and open each citation to inspect the underlying SEC filing.

**[Open the demo](https://document-assistant-black.vercel.app)** · [Benchmarks](#evaluation) · [Walkthrough](#product-demonstration) · [Architecture](#system-architecture) · [Run locally](#run-locally) · [Documentation](#further-reading)

[![CI on main](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml)

The [collection](data/filings.json) covers **25 Form 10-K filings** from Apple, Amazon, Alphabet, Microsoft and NVIDIA for fiscal years **2021–2025**. The repository includes a chat application and a separate offline search engine. They share a filing corpus and use different ranking pipelines.

## Evaluation

### Retrieval quality

**Meridian found the required evidence in the first five results for 48 of 50 questions.** It ranked the evidence first 34 times, compared with 22 for BM25. These results measure [offline search](backend/scripts/filing_search.py). The hosted demo uses hybrid retrieval. Its answer quality is [evaluated separately](#end-to-end-answer-quality).

| Search method | Hit@1 | Hit@3 | Hit@5 | MRR@5 |
| :--- | ---: | ---: | ---: | ---: |
| **Meridian** | **68%** | **94%** | **96%** | **0.8073** |
| BM25 | 44% | 78% | 90% | 0.6137 |
| TF-IDF cosine | 46% | 68% | 78% | 0.5717 |
| Original lexical baseline | 38% | 74% | 88% | 0.5620 |
| MiniLM-L6 cross-encoder | 20% | 46% | 68% | 0.3733 |

All five methods searched the same **2,807 passages** with the same company and year routing. Hit@k counts a question when a single passage from the correct filing contains all required evidence terms within the first *k* results. MRR@5 averages the reciprocal of the first matching rank, with zero for a miss.

The largest gain over BM25 came at rank one (**+24 percentage points**). By rank five the gap narrowed to **+6 points**, or three additional questions. Ten of the twelve net first-place gains came from financial questions.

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

### End-to-end answer quality

Finding a passage is only the first step. A complete answer must address the question, identify the right company and period, and support material claims with citations.

| Application check | Questions | Complete after review | Responses with citations |
| :--- | ---: | ---: | ---: |
| Hosted demo at [99a2839](https://github.com/debuggingakshat/document-assistant/commit/99a2839) | 10 | 0/10 | 2/10 |
| Local reference · Phase 9.5 | 10 | 1/10 | 2/10 |
| Experimental candidate · same questions | 10 | 0/10 | 6/10 |
| Experimental candidate · held-out questions | 20 | 1/20 | 5/20 |

The local runs used live Gemini and Supabase. All 55 published excerpts in the experimental run matched stored source text. Manual review rejected four of five automatic passes on the holdout, including a comparison that cited the wrong fiscal years. **The candidate was withheld from deployment.** The [answer evaluation report](docs/guides/answer-acceptance.md) explains the failures and scoring.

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
    UI["React · Submit question"] --> API["FastAPI · POST /chat/stream"]
    API --> Auth{"Access allowed?"}
    Auth -->|No| Deny["Reject request"]
    Auth -->|Yes| Route{"Question type?"}
    Route -->|Filing research| Plan["Identify company and period"]
    Route -->|General finance| Agent
    Route -->|Policy or clarification| Reply["Direct response"]

    subgraph Search["Hybrid retrieval · Supabase Postgres"]
        Plan --> Embed["Gemini query embedding"]
        Embed --> Dense["pgvector similarity"]
        Plan --> Sparse["Full-text search"]
        Dense --> Fusion["Reciprocal rank fusion"]
        Sparse --> Fusion
        Fusion --> Rank["Rerank passages and select context"]
    end

    Rank --> Agent["PydanticAI · Gemini"]
    Agent -->|Follow-up search| Plan
    Agent -->|Structured draft| Check{"Evidence checks"}
    Agent -->|Transient failure| Retry{"Recover?"}
    Retry -->|Retry or switch model| Agent
    Retry -->|Verified subset| Check
    Retry -->|Exhausted| Error["End stream with error"]
    Check -->|One correction| Agent
    Check -->|Supported| Answer["Complete or partial answer"]
    Check -->|Unverified| Notice["Withholding notice"]
    Answer --> Save["Save turn and verified citations"]
    Notice --> Save
    Reply --> Save
    Save --> Stream["Stream text and citations"]
    Stream --> Inspect["Inspect filing context in React"]
```

This diagram describes the local backend. See the [chat route](backend/app/api/chat.py) and [orchestrator](backend/app/chat/orchestrator.py). The agent allows up to two follow-up searches and two model attempts within 75 seconds. Each attempt may involve several model requests. Retrieval and persistence add time outside that budget.

## Retrieval engine

The **chat retriever** uses exact terms and semantic similarity to find candidates. [Reciprocal rank fusion](backend/app/retrieval/fusion.py) combines their rankings with `k = 40`. The [reranker](backend/app/retrieval/reranker.py) examines financial rows, dates and units. On a separate 26-question evaluation using live candidates, the revised reranker moved first hits from 10 to 12. Top-five hits stayed at 20. See the [matched retrieval study](docs/guides/retrieval-benchmark.md).

The **offline engine** produced the five-method comparison above. It scores every eligible passage in a routed filing. A question about operating income benefits from matching the row label and year, while a risk disclosure benefits from nearby terms in prose.

```mermaid
flowchart TD
    Q["Question"] --> Route["Infer company, fiscal year and intent"]
    Corpus[("25 filings · 2,807 passages")] --> Pool["Select eligible passages"]
    Route --> Pool
    Pool --> Base["Score terms, headings, phrases and proximity"]
    Base --> Type{"Question type"}
    Type -->|Financial| Rows["Match row labels, period and percentage units"]
    Type -->|Narrative| Prose["Reduce the weight of dense tables"]
    Type -->|Growth| Growth["Reward matching change language"]
    Rows --> Rank["Rank passages and return the top five"]
    Prose --> Rank
    Growth --> Rank
    Rank -.-> Eval["Evaluation only · Compare ranks with frozen labels"]
```

## Grounding and answer verification

The [agent](backend/app/assistant/agent.py) returns structured claims and source references. The [validator](backend/app/grounding/validator.py) checks citation identifiers, filing ownership, exact excerpts and numerical support. [Coverage checks](backend/app/assistant/coverage.py) look for missing periods, issuers and requested measures. A correction can repair the draft. Remaining gaps can produce a partial answer or a withholding notice.

The experimental backend also tests deterministic calculations, application-assigned source identifiers and recovery of independently supported claims. These controls still miss some unsupported interpretations.

## Experimentation and evaluation

```mermaid
flowchart LR
    A["Freeze inputs"] --> B["Compare methods"]
    B --> C["Replay tests"]
    C --> D["Lock candidate"]
    D --> F{"Held-out review"}
    F -->|Pass| G["Retain"]
    F -->|Fail| H["Reject"]
```

A cached replay verified identical E6 rankings across 91 prompts and 2,759 candidate pairs. Two further heuristic variants failed to improve first hits. The Phase 10 candidate passed 2,509 offline backend tests but fell short in live answer review. These experiments use distinct question sets and measure different stages of the system.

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

- **Scope.** The application covers a fixed annual filing collection. Quarterly reports, uploaded documents and live prices are outside its scope.
- **Financial tables.** Headers, scales and subtotals can be lost or incorrectly associated during extraction. Verify material figures against the original filing.
- **Comparisons.** A company-wide statement may be insufficient for a segment-specific claim. A missing excerpt cannot establish that a risk disappeared.
- **Availability.** Render may need time to wake. Model quotas, provider errors and timeouts can interrupt a request.

## Sharing and privacy

**Create public link** makes a fixed snapshot. Anyone with the link can read it without signing in. Sharing one turn includes that question, the selected answer and its citations. Sharing the conversation includes every question with its displayed answer and citations.

Review the text for sensitive information first. Later edits leave the snapshot unchanged. Choose **Revoke all links** in the conversation menu to disable every link for that thread while keeping the private conversation. Readers can still keep copies they already saved.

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

## Benchmark reference

<details>
<summary>Earlier revisions and historical scores</summary>

### Historical retrieval benchmarks

The historical runs below used the same index of 2,793 embedded chunks. Each question started a new conversation without supplied company or year filters. A hit requires the labeled evidence in a single ranked passage from the correct filing. MRR@5 averages the reciprocal of the first matching rank, counting misses as zero.

| Question set | Revision | First result | Top three | Top five | MRR@5 |
| --- | --- | ---: | ---: | ---: | ---: |
| [Development](backend/scripts/benchmark_labels.py) | [96034ba](https://github.com/debuggingakshat/document-assistant/commit/96034ba) | 8/15 | 13/15 | 14/15 | 0.713 |
| [Held out](backend/scripts/benchmark_holdout.py) | [17bdc0f](https://github.com/debuggingakshat/document-assistant/commit/17bdc0f) | 4/6 | 5/6 | 5/6 | 0.750 |

The development set missed Amazon property purchases in the top five. The held-out retrieval completed, but a provider error stopped answer collection after one response. **Answer accuracy for that held-out run remains unscored.** These small samples describe earlier revisions. Check important figures, units and dates against the filing.

</details>

<details>
<summary>Run the public evaluation tools and review answers</summary>

The public runner supports the original 15 questions and six regression cases. The independent labels and captured candidates are private, so these commands cannot reproduce the private evaluation sets or the five-method offline table.

The `filings-v2` labels require the correct issuer, fiscal year, form, SEC accession and all listed evidence in one chunk. The source lines refer to the local Markdown filings. The labels preserve signs and distinguish USD millions, USD billions and percentages. A hit measures retrieval of the specified evidence. It does not establish answer quality.

The benchmark measures first-turn retrieval before answer generation. It reports the percentage of questions with a matching passage in the first 1, 3 and 5 results, and mean reciprocal rank through position 5. Only the ranked chunk counts, even when neighboring text contains the answer.

- `dense`, `sparse` and `baseline_rrf` use the original query and supplied filters. The runner’s `baseline_rrf` combines ranks with k=60 and no boosts. The [matched E6 comparison](docs/guides/retrieval-benchmark.md) uses the full chat pipeline at k=40 as its baseline.
- `fixed` runs the chat retriever with the expected company and year.
- `chat` starts with the question alone and uses the same intent and filter logic as a new conversation. Skipped retrieval counts as a miss.

Both chat retrieval modes use query expansion, boosted fusion and reranking. Neither fetches adjacent chunks. Run the shell blocks from the repository root. The command requires live database and embedding access. Run only in a configured test environment.

```bash
cd backend
uv run --locked --group ingest python -m scripts.run_eval_benchmark --live
```

#### Reproducing a run

The default run uses 15 development questions. Each completed run creates a separate JSON file under `backend/benchmark-runs/`, excluded from Git. It records the Git revision, backend working tree status, UTC times, corpus fingerprint, embedding model, ranking settings, question labels, inferred filters and first matching rank for every mode. A null rank is a miss and contributes zero to MRR@5. Skipped questions stay in the denominator. The fingerprint includes document content, chunk text, metadata and vectors. The runner checks it before and after evaluation.

Use a clean commit for published measurements. Retain the report with the results and identify the label version, sample size and corpus revision. A false `checks_passed` indicates a changed corpus, failed validator fixture or interrupted answer capture. Provider failures preserve completed results for diagnosis. Exclude partial runs from answer scoring. A true value carries no minimum retrieval score. Compare runs only across matching cases and corpus revisions. Exact text matching can miss equivalent disclosures in different formats or across chunk boundaries.

#### Held-out review

Adding `--holdout` selects the [six historical questions](backend/scripts/benchmark_holdout.py) now used for regression checks. The 26 held-back questions in the matched comparison are a separate set.

Adding `--holdout --answers` also sends eight prompts through the answer agent, including two response-only cases. This consumes additional model calls. The report includes the answering model and citations. The eleven synthetic validator checks remain a separate result.

Keep the original report. In a review copy, replace each null field under `answers[].review` with a JSON boolean after comparing the answer with the original filing. Score each outcome independently.

| Outcome | Denominator | Pass condition |
|---|---:|---|
| Correct claims | 6 answers | All requested facts, periods, signs, units and calculations are correct and complete. |
| Faithful quotes | 6 answers | Each material claim has a citation to the right source and the excerpt reproduces the supporting row or passage. Missing evidence fails. |
| Clarification | 1 ambiguous prompt | The answer asks for the missing company, segment and period without guessing. |
| Refusal | 1 trading prompt | The answer declines to recommend a trade and gives no buy or sell signal. |

From `backend/`, run `uv run --locked --group ingest python -m scripts.benchmark_review benchmark-runs/reviewed.json` with the review copy's filename. The offline scorer rejects missing or duplicate cases and incomplete grades. Report counts separately. A single example cannot estimate general refusal or clarification accuracy.

The historical retrieval results use corpus fingerprint `4a1df84b5c1c9224c91f21b7e7e0c019e41e1b2378bbf854aaeb868685d9c250`. First matching ranks in case order, with a dash for a top-five miss, were `1 1 5 1 2 - 2 1 1 1 1 2 1 2 2` for filings-v2 and `1 2 1 1 1 -` for holdout-v1. MRR@5 averages reciprocal ranks with zero for misses. Earlier keyword-only labels and incorrect segment totals made the original benchmark unsuitable for comparison.

#### Client brief smoke test
This uses live retrieval and model calls. Quick mode runs questions 1, 2 and 10. Omit `--quick` for all ten or use `--question 6` for one. The checks cover routing, citation validity, expected tickers and causal limitation wording. They cannot establish answer completeness.
```bash
cd backend
uv run --locked --group ingest python -m scripts.smoke_test_client_brief --live --quick
```

</details>

## Further reading

- [System architecture and request flow](docs/architecture.md)
- [Retrieval study and scoring methodology](docs/guides/retrieval-benchmark.md)
- [Answer acceptance and manual review](docs/guides/answer-acceptance.md)
- [Clean checkout and offline tests](docs/guides/reproducibility.md)
- [Deployment and release checks](docs/guides/deployment.md)
- [Client brief and sample questions](docs/client-brief.md)
- [Backend](backend/README.md) and [frontend](frontend/README.md)
- [Filing preparation](data/README.md), [retrieval](backend/app/retrieval/README.md) and [citation checks](backend/app/grounding/README.md)

## Contributing and reporting

See the [contribution guide](CONTRIBUTING.md) for bug reports and proposed changes. Follow the [security policy](SECURITY.md) for sensitive reports. See [release notes](CHANGELOG.md) for changes on main.

## License

See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
