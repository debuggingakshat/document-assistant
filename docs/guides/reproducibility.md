# Clean checkout checks

Use CPython 3.13.16 and uv 0.12.23, Node 24.13.0 and pnpm 12.9.1. The backend manifest permits Python 3.12+, while the project selects the tested patch release. Node and pnpm versions are recorded in the frontend. Run from the repository root with no service credentials, local environment files, corpus or database. The first install needs registry access. With populated caches you can add `--offline` to uv and pnpm installs and uv builds.

```bash
cd backend
uv lock --check
uv sync --locked --group ingest
uv pip check
uv run --locked --offline --group ingest ruff check
uv run --locked --offline --group ingest pytest -m "not integration"
uv build --wheel
cd ..
backend/.venv/bin/python -m unittest discover -s data
uv run --project backend --locked --group ingest python data/convert_to_markdown.py --help
cd frontend
pnpm config get --location project minimumReleaseAge
pnpm install --frozen-lockfile
pnpm exec tsc --noEmit
pnpm lint
pnpm build
node --experimental-strip-types --test tests/chatProtocol.test.mjs
cd ..
git diff --exit-code -- backend/uv.lock frontend/pnpm-lock.yaml
```

Expect 10080 minutes from pnpm. Both managers use a seven-day release delay for resolution. Keep both lockfiles under version control. The production frontend build runs the referenced TypeScript projects with `tsc -b`. Check [browser flows](../../frontend/AGENTS.md) separately.

The wheel includes the app, system instructions and ingest package because retrieval imports its embedder. Use the source checkout for Alembic, scripts and the optional ingestion dependencies. Run corpus commands from [the data guide](../../data/README.md). Only the metadata and checksums in `data/filings.json` are tracked. Downloaded HTML, generated Markdown, manifests and local benchmark reports stay out of Git.

## Runtime configuration

The [declared policy](../../AGENTS.md) specifies Railway and OpenAI. The current implementation uses Render, Vercel and Google Gemini with Supabase. This discrepancy awaits an owner decision. These instructions document the existing implementation without changing that policy.

For a running service, use the [backend](../../backend/.env.example) and [frontend](../../frontend/.env.example) examples. Use explicit CORS origins. The API requires a supported model and a Gemini key. Both chat and embeddings prefer the comma-separated GEMINI_API_KEY list and accept GOOGLE_API_KEY when the first list is empty. The indexed corpus requires gemini-embedding-001 at 768 dimensions. Keep provider keys, service role and database URL on the server. VITE_ values are public at build time.

## Continuous integration

[CI](../../.github/workflows/ci.yml) runs on pushes to main, pull requests targeting main and manual dispatch. The [run history](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml) shows separate backend, frontend and documentation results. A push to main starts checks after publication. CI does not gate deployment or run migrations.

The jobs use standard Ubuntu runners with read-only repository contents, no persisted checkout credentials, no production secrets and no uploaded artifacts. [GitHub's billing policy](https://docs.github.com/en/billing/concepts/product-billing/github-actions) covers free standard runners for public repositories. Recheck costs before changing visibility or runner class.

From the repository root, run `python3 .github/check_links.py` to check tracked Markdown inline links, local HTML image paths and heading anchors. The checker skips external URLs and fenced examples. Keep the manual browser pass for UI changes. Check desktop and narrow layouts, light and dark themes, success and failure states, keyboard focus and citation navigation. Live provider and database exercises remain separate.
