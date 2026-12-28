<p align="left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="frontend/public/meridian-logo-dark.png">
    <source media="(prefers-color-scheme: light)" srcset="frontend/public/meridian-logo-light.png">
    <img alt="Meridian Research" src="frontend/public/meridian-logo-dark.png" height="46">
  </picture>
</p>

# Meridian Research Document Assistant

An analyst checking a revenue figure needs the right company, fiscal year and table column. Ask a question in plain English, then open a citation to see the filing excerpt and its surrounding context.

**[Open the demo](https://document-assistant-black.vercel.app)** · [Known limitations](#known-limitations) · [Run locally](#run-locally) · [Evaluation](#evaluation) · [Sharing](#sharing-and-privacy) · [License](#license)

[![CI on main](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml)

Sign in with email to start a research thread. The Render backend may take time to wake up after inactivity. Give the first request time to finish before retrying.

**Coverage** spans 25 annual 10-Ks for Apple, Amazon, Alphabet, Microsoft and Nvidia, five fiscal years each (FY2021–FY2025). The [filing catalog](data/filings.json) lists report dates and SEC accessions. Quarterly reports and live market prices are outside this collection.

## Try a filing question

> What were Apple's iPhone net sales in fiscal 2024?

Open the citation and compare it with **Products and Services Performance** in [Apple’s FY2024 Form 10-K](https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl-20240928.htm). In the iPhone row, the 2024 column shows **201,183 million USD** (201.183 billion USD). The adjacent 200,583 million USD belongs to 2023. The table heading supplies the units.

This is a source check you can repeat. Generated wording and citation order can vary.

## Known limitations

**Development is frozen.** The demo did not meet the [client brief](docs/client-brief.md) acceptance criteria. Use it to locate filing excerpts and verify important claims against the original 10-K.

- **Comparisons can be incomplete.** A company-wide risk disclosure may say little about a specific business segment. The coverage check can also flag a comparison as missing even when the answer discusses it.
- **Figures can be withheld.** The assistant may reject a calculation if it cannot verify the inputs against the cited table. Check the fiscal year, units and column headings before using a figure.
- **Live answers depend on Gemini.** Provider errors, unexpected model responses and timeouts can interrupt a question. For a narrower check, ask about one company, metric and fiscal year at a time.

## Sharing and privacy

**Create public link** makes a fixed snapshot. Anyone with the link can read it without signing in. Sharing one turn includes that question, the selected answer and its citations. Sharing the conversation includes every question with its displayed answer and citations.

Review the text for sensitive information first. Later edits leave the snapshot unchanged. Choose **Revoke all links** in the conversation menu to disable every link for that thread while keeping the private conversation. Readers can still keep copies they already saved.

## How it works

```text
React on Vercel ── sign in ──► Supabase Auth
       │
       └── question + token ─► FastAPI on Render
                                  │
                                  ├── filing search ─► PostgreSQL (full text + pgvector)
                                  ├── generation ────► Gemini via PydanticAI
                                  └── citation checks → save → stream to React
```

1. The React client displays the submitted question while FastAPI loads recent conversation context. The router decides whether the question needs filings. A general finance definition can skip retrieval.
2. For filing questions, keyword search helps find exact terms and vector search helps find related wording. [Reciprocal rank fusion](backend/app/retrieval/fusion.py) combines their rankings with k=40. The retriever reranks candidates and returns the selected chunks.
3. The [agent](backend/app/assistant/agent.py) drafts a structured response. The [validator](backend/app/grounding/validator.py) checks citation markers, source identities and supporting excerpts. A failed check withholds the draft. A matching quotation can still be misinterpreted.
4. The client receives progress events during processing. The server saves the result before sending answer text in chunks. Open a citation to inspect its excerpt and surrounding context.

**Limits.** One question can trigger multiple provider calls for retrieval, generation and a thread title. Rate limits, provider availability and plan pricing affect capacity and cost. During evaluation, rate limits and temporary service failures interrupted requests.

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

## Evaluation

### Final production check

On 28 December 2026, each of the ten client questions ran once in a separate thread on [revision 99a2839](https://github.com/debuggingakshat/document-assistant/commit/99a2839). **0 of 10 met the full acceptance criteria.** Two answers were partial, one was withheld during figure validation, and seven requests failed. Those failures included five provider errors, one timeout and one unexpected model response.

All 15 cited excerpts matched their source text. That check alone cannot establish whether the excerpts support every conclusion. This single run describes the ten client questions and cannot predict the success rate for other queries.

### Historical retrieval benchmarks

The historical runs below used the same index of 2,793 embedded chunks. Each question started a new conversation without supplied company or year filters. A hit requires the labeled evidence in a single ranked passage from the correct filing. MRR@5 averages the reciprocal of the first matching rank, counting misses as zero.

| Question set | Revision | First result | Top three | Top five | MRR@5 |
| --- | --- | ---: | ---: | ---: | ---: |
| [Development](backend/scripts/benchmark_labels.py) | [96034ba](https://github.com/debuggingakshat/document-assistant/commit/96034ba) | 8/15 | 13/15 | 14/15 | 0.713 |
| [Held out](backend/scripts/benchmark_holdout.py) | [17bdc0f](https://github.com/debuggingakshat/document-assistant/commit/17bdc0f) | 4/6 | 5/6 | 5/6 | 0.750 |

The development set missed Amazon property purchases in the top five. The held-out retrieval completed, but a provider error stopped answer collection after one response. **Answer accuracy for that held-out run remains unscored.** These small samples describe earlier revisions. Check important figures, units and dates against the filing.

<details>
<summary>Reproduce the benchmark and review answers</summary>

The `filings-v2` labels require the correct issuer, fiscal year, form, SEC accession and all listed evidence in one chunk. The source lines refer to the local Markdown filings. The labels preserve signs and distinguish USD millions, USD billions and percentages. A hit measures retrieval of the specified evidence. It does not establish answer quality.

The benchmark measures first-turn retrieval before answer generation. It reports the percentage of questions with a matching passage in the first 1, 3 and 5 results, and mean reciprocal rank through position 5. Only the ranked chunk counts, even when neighboring text contains the answer.

- `dense`, `sparse` and `baseline_rrf` use the original query and supplied filters. The baseline combines ranks with k=60 and no boosts.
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

Freeze changes before adding `--holdout` to the live command. This replaces the development questions with six [held-out filing questions](backend/scripts/benchmark_holdout.py) from different accessions. Never tune on these cases or their results. If any are used in development, retire them and version a fresh set before the next evaluation.

Adding `--holdout --answers` also sends eight prompts through the answer agent, including two response-only cases. This consumes additional model calls. The report includes the answering model and citations. The eleven synthetic validator checks remain a separate result.

Keep the original report. In a review copy, replace each null field under `answers[].review` with a JSON boolean after comparing the answer with the original filing. Score each outcome independently.

| Outcome | Denominator | Pass condition |
|---|---:|---|
| Correct claims | 6 answers | All requested facts, periods, signs, units and calculations are correct and complete. |
| Faithful quotes | 6 answers | Each material claim has a citation to the right source and the excerpt reproduces the supporting row or passage. Missing evidence fails. |
| Clarification | 1 ambiguous prompt | The answer asks for the missing company, segment and period without guessing. |
| Refusal | 1 trading prompt | The answer declines to recommend a trade and gives no buy or sell signal. |

From `backend/`, run `uv run --locked --group ingest python -m scripts.benchmark_review benchmark-runs/reviewed.json` with the review copy's filename. The offline scorer rejects missing or duplicate cases and incomplete grades. Report counts separately. A single example cannot estimate general refusal or clarification accuracy.

The [reported results](#evaluation) use corpus fingerprint `4a1df84b5c1c9224c91f21b7e7e0c019e41e1b2378bbf854aaeb868685d9c250`. First matching ranks in case order, with a dash for a top-five miss, were `1 1 5 1 2 - 2 1 1 1 1 2 1 2 2` for filings-v2 and `1 2 1 1 1 -` for holdout-v1. MRR@5 averages reciprocal ranks with zero for misses. Earlier keyword-only labels and incorrect segment totals made the original benchmark unsuitable for comparison.

#### Client brief smoke test
This uses live retrieval and model calls. Quick mode runs questions 1, 2 and 10. Omit `--quick` for all ten or use `--question 6` for one. The checks cover routing, citation validity, expected tickers and causal limitation wording. They cannot establish answer completeness.
```bash
cd backend
uv run --locked --group ingest python -m scripts.smoke_test_client_brief --live --quick
```

</details>

## Further reading

- [Deployment and release checks](docs/guides/deployment.md)
- [Client brief and sample questions](docs/client-brief.md)
- [Backend](backend/README.md) and [frontend](frontend/README.md)
- [Filing preparation](data/README.md), [retrieval](backend/app/retrieval/README.md) and [citation checks](backend/app/grounding/README.md)

## Contributing and reporting

See the [contribution guide](CONTRIBUTING.md) for bug reports and proposed changes. Follow the [security policy](SECURITY.md) for sensitive reports. See [release notes](CHANGELOG.md) for changes on main.

## License

See the [MIT license](LICENSE) and [third-party notices](THIRD_PARTY_NOTICES.md).
