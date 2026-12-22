# Backend — Document Assistant

FastAPI service for **Document Assistant**, providing grounded SEC 10-K search, citation verification, and real-time streaming for equity research analysts. Python 3.12+ and [uv](https://docs.astral.sh/uv/) required.

---

## Subsystem Architecture & Documentation

The backend is organized into specialized engines with dedicated documentation:

- [Assistant Reasoning Engine (`app/assistant/README.md`)](app/assistant/README.md): PydanticAI agent orchestrator, system prompt contract, tool definitions, and SSE streaming pipeline.
- [Grounding Safety Engine (`app/grounding/README.md`)](app/grounding/README.md): Automated citation validator enforcing fail-closed hallucination rejection and refusal boundaries.
- [Retrieval Engine (`app/retrieval/README.md`)](app/retrieval/README.md): Local dense vector search (BGE-768 on MPS), full-text Postgres search, Reciprocal Rank Fusion (RRF), and context window expansion.

---

## Setup & Running

```bash
cd backend
cp .env.example .env   # fill in real values
uv sync
```

Configuration is managed centrally in `app/config.py`.

### Run Development Server

```bash
uv run uvicorn app.main:app --reload --port 8000
```

- API Base: `http://127.0.0.1:8000`
- Health check: `http://127.0.0.1:8000/health`
- OpenAPI Swagger docs: `http://127.0.0.1:8000/docs`

---

## Database Migrations

Managed via Alembic against Supabase PostgreSQL:

```bash
uv run alembic upgrade head
```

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

For transaction checks use a disposable PostgreSQL instance with a private Unix socket, database `postgres` and a `localtest` role allowed to create schemas. Set `TEST_POSTGRES_SOCKET` to the full socket file path and run `uv run pytest tests/chat/test_turn_transactions.py --run-integration`. The tests create and drop isolated schemas. They never use the application database URL.

For chat requests reuse the same `requestId` UUID when retrying a submission. Send a new UUID for an intentional regeneration. Edits also require `confirmEdit: true` and `lastMessageId` from the confirmed conversation. A successful edit permanently replaces the selected answer versions and subsequent turns. A failed transaction keeps the old conversation intact. Reload history if the stream ends without a completion event.

Live checks require explicit opt-in. The tokenizer check may download a vocabulary. The embedding check calls Google and consumes quota. Set `TEST_GEMINI_API_KEY` in the shell to a dedicated test key before running both.

```bash
uv run --locked --group ingest pytest -m integration --run-integration
```

The following standalone scripts also use live services. Run them only with a configured test environment.

```bash
# Run questions 1, 2 and 10. Omit --quick for all ten.
uv run python -m scripts.smoke_test_client_brief --live --quick

# Run retrieval verification
uv run python scripts/verify_retrieval.py
```

More setup and migration details: [docs/guides/backend-setup.md](../docs/guides/backend-setup.md).
