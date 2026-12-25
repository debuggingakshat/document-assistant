# Backend — Document Assistant

FastAPI service for **Document Assistant**, providing grounded SEC 10-K search, citation verification, and real-time streaming for equity research analysts. Python 3.12+ and [uv](https://docs.astral.sh/uv/) required.

---

## Subsystem Architecture & Documentation

The backend is organized into specialized engines with dedicated documentation:

- [Assistant Reasoning Engine (`app/assistant/README.md`)](app/assistant/README.md): PydanticAI agent orchestrator, system prompt contract, tool definitions, and newline-delimited chat stream.
- [Grounding Safety Engine (`app/grounding/README.md`)](app/grounding/README.md): Citation checks that withhold drafts when validation fails.
- [Retrieval Engine (`app/retrieval/README.md`)](app/retrieval/README.md): Google embeddings with pgvector, full-text Postgres search, Reciprocal Rank Fusion (RRF), and context window expansion.

---

## Setup and running

Follow [local setup](../README.md#run-locally) for dependencies, configuration, data and startup. Use the [deployment guide](../docs/guides/deployment.md) for hosted environments. The local API exposes interactive documentation at `http://localhost:8000/docs`.

For editors and notebooks, select the interpreter in `backend/.venv`. The editable install makes `app` and `ingest` importable without changing `PYTHONPATH`.

## Operations

Build from the backend source directory with `uv sync --frozen --no-dev` after checking the lockfile with `uv lock --check`. Keep the ingest group for offline corpus jobs and the full test suite. Start with `.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port "$PORT"`.

Use `/health` or `/healthz` for process liveness. Use `/ready` for database readiness. It runs a single pooled `SELECT 1` and returns 503 on failure, overlap or a three-second deadline. A timed-out worker can continue until the driver returns. This check does not validate migrations, Supabase Auth or Gemini availability.

Set `ALLOWED_ORIGINS` to explicit browser origins separated by commas or encoded as a JSON array. Match the browser's scheme, host and port. Use the response's `X-Request-ID` to find related logs. The `http_request_ended` duration includes streaming. Check `chat_stream_failed` even on HTTP 200. The `model_request_failed` event includes the provider status and per-turn request count. A 429 indicates throttling and a 503 indicates service unavailability. Check the provider dashboard for remaining quota.

## Database Migrations

Run from `backend/` with the target environment configured. [Alembic](alembic/env.py) reads `DATABASE_URL` from the application settings. Use a direct or session connection. Compare the database revision with the checkout head before applying reviewed changes.

```bash
uv run --locked alembic current
uv run --locked alembic heads
uv run --locked alembic history
```

Rehearse pending revisions on a separate database and confirm a recovery plan before upgrading an existing installation. Revision `71b8e504c327` requires unique chunk positions per filing. Resolve conflicts using the [corpus guide](../data/README.md#resuming-an-import). Revision `873ff321ca56` retains filing versions and restricts deletion of cited chunks.

Apply with `uv run --locked alembic upgrade head`, then rerun `current` and compare with `heads`. CI and API startup leave migrations to the operator.

For schema development, generate a draft with `uv run --locked alembic revision --autogenerate -m "describe the change"` after editing the models. Review extensions, vector dimensions, generated search columns, HNSW and GIN indexes, and access policies explicitly.

Revision `e73f9b1248ad` adds missing pin and archive flags and enables row-level security on the remaining tables. It preserves saved preferences and stops if existing flags have incompatible definitions. Downgrading keeps the flags and protections because they may predate the migration.

For each new backend-only table, enable row-level security and revoke any default grants to `anon` and `authenticated` in the same migration transaction.

---

## Verification & Testing

From `backend/`, install the locked test and ingestion dependencies once. The ingestion group includes the Docling formats used for SEC HTML and Markdown. The API deployment can omit this group.

```bash
uv sync --locked --group ingest
uv run --locked --offline --group ingest pytest -m "not integration"
```

No local `.env` or provider key is needed. The suite uses a small local tokenizer vocabulary, a test title model and simulated Google embedding responses. Unexpected Python socket connections or lookups fail the offline tests, including attempts caught by fallback logic.

For transaction checks use a disposable PostgreSQL instance with a private Unix socket, database `postgres` and a `localtest` role allowed to create schemas. Set `TEST_POSTGRES_SOCKET` to the full socket file path and run `uv run --locked --group ingest pytest tests/chat/test_turn_transactions.py --run-integration`. The tests create and drop isolated schemas. They never use the application database URL.

For chat requests reuse the same `requestId` UUID when retrying a submission. Send a new UUID for an intentional regeneration. Edits also require `confirmEdit: true` and `lastMessageId` from the confirmed conversation. A successful edit permanently replaces the selected answer versions and subsequent turns. A failed transaction keeps the old conversation intact. Reload history if the stream ends without a completion event.

Live checks require explicit opt-in. The tokenizer check may download a vocabulary. The embedding check calls Google and consumes quota. Set `TEST_GEMINI_API_KEY` in the shell to a dedicated test key before running both.

```bash
uv run --locked --group ingest pytest -m integration --run-integration
```

The following standalone scripts also use live services. Run them only with a configured test environment.

```bash
# Run questions 1, 2 and 10. Omit --quick for all ten.
uv run --locked python -m scripts.smoke_test_client_brief --live --quick

# Run retrieval verification
uv run --locked python -m scripts.verify_retrieval
```

Question 10 requires a verified excerpt mentioning generative AI or margins and a statement explaining the limits of attributing margin improvements to generative AI. A bare refusal can be safe in chat while leaving the evidence request unanswered. The wording checks are heuristic and still need analyst review.

For questions 3 and 4, chat and the runner check named NVIDIA Data Center and Microsoft cloud disclosure topics across an explicit filing range. A topic needs matching language in a claim and its cited excerpt within that range. Both endpoint filings must support at least one requested topic each. Reviewers still need to assess whether the answer explains changes over time.

For single-company financial comparisons naming at least two recognized categories, chat and the client brief runner check Apple product categories, Amazon segments and Alphabet revenue categories. Each label must appear in a claim and its cited excerpt. This can miss abbreviated labels or table headings outside the excerpt. Explicit year ranges require cited support per category at both endpoints. Open-ended trend requests require two distinct years per category. Years must appear in the claim and excerpt, using the filing year when the excerpt has no year. This structural check does not verify intermediate years, calculations or the interpretation of trends.

The client brief runner checks verified citations for each explicitly named issuer in comparisons. For capital expenditures and purchase commitments it also checks matching terms in the claim and excerpt. Missing coverage fails the case and lists the gaps. A pass still requires human review for meaning, period coverage and accuracy. Explicit requests for all five companies and standalone “For each company,” prompts check all five issuers. These checks require the latest filing when requested and both endpoint filings for language comparisons phrased as “between 2021 and 2025”. They do not establish that the passages show a material change.
