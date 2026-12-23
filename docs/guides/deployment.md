# Deploy Document Assistant

Use the [local setup](../../README.md#run-locally) for a new checkout and the [clean checkout checks](reproducibility.md) before release. This guide describes the current service layout. Record the commit for each deployment so you can compare the running versions with the [CI workflow](../../.github/workflows/ci.yml).

## Supabase

Use a separate project for rehearsal. Enable email and password sign-in. Set the Auth site URL to the frontend origin for that environment and review allowed redirects when the domain changes. [Sign-up](../../frontend/src/pages/SignUpPage.tsx) supplies no custom redirect. When registration returns no session, follow the confirmation email before signing in.

Use one project for both services. Copy values into the hosting environment settings using the [API template](../../backend/.env.example) and [browser template](../../frontend/.env.example).

| Value | Render | Vercel |
| --- | --- | --- |
| Project URL | `SUPABASE_URL` | `VITE_SUPABASE_URL` |
| Public anonymous key | `SUPABASE_ANON_KEY` | `VITE_SUPABASE_ANON_KEY` |
| Service role | `SUPABASE_SERVICE_ROLE_KEY` | Omit |
| PostgreSQL connection | `DATABASE_URL` | Omit |
| Gemini key | `GEMINI_API_KEY` | Omit |

Confirm the target database and extension availability (`vector`, `pg_trgm`). Follow the [migration procedure](../../backend/README.md#database-migrations) separately from service startup. For an empty database, [prepare and import filings](../../README.md#prepare-the-filings) from a checkout with ingestion dependencies. For an existing corpus, follow the [recovery procedure](../../data/README.md#resuming-an-import) to preserve citation IDs. Deploying application code does not require rebuilding the corpus.

## Render API

Use a web service rooted at `backend` with the [tested Python and uv versions](reproducibility.md). Use the build and start commands in [backend operations](../../backend/README.md#operations). Keep the model and embedding settings in sync with [API configuration](../../backend/app/config.py). Run ingestion separately from the web process.

Set `ALLOWED_ORIGINS` to the exact HTTPS origin of the frontend. List additional trusted origins explicitly. When moving domains, update this setting and Supabase Auth together. Restart the API after changing its environment.

The [shared database engine](../../backend/app/database/engine.py) checks connections at checkout. Budget up to 15 simultaneous connections per process for that pool (five regular and ten overflow). Allow room for migrations and other database clients before increasing worker count.

## Vercel frontend

Use `frontend` as the project root. Install with `pnpm install --frozen-lockfile`, build with `pnpm build` and publish `dist`. The [package manifest](../../frontend/package.json) pins pnpm and specifies Node.js 24.

Set `VITE_API_BASE_URL` to the public HTTPS origin of the Render API. The [browser configuration](../../frontend/src/lib/env.ts) requires this and both public Supabase values at build time. Rebuild after changing any of them. Keep the [SPA rewrite](../../frontend/vercel.json) so direct requests to [client routes](../../frontend/src/App.tsx) load the app.

## Release checks

1. Compare both deployed revisions with the intended commits. Check the [CI results](https://github.com/debuggingakshat/document-assistant/actions/workflows/ci.yml) separately. A successful build alone cannot confirm the running revision.
2. Request `/health` and `/ready` on the API. Allow for a cold start. If only readiness fails, check database connectivity and pool pressure. Both can pass with pending migrations or an empty index.
3. Open `/login` directly, sign in with a test account and refresh an existing test thread at `/chat/<threadId>`. A hosting 404 on refresh points to the rewrite or output directory. For browser request failures, compare the built API URL with the actual service and the browser origin with the API allowlist.
4. During a planned live test, submit the [sample question](../../README.md#try-a-filing-question) once. Inspect the citation, units and year, then reload the saved answer. A successful HTTP status can still accompany a stream failure. Check [request and provider logs](../../backend/README.md#operations) before spending quota on a retry.
5. For a sharing check, use disposable content. Open the public snapshot in a signed-out window and refresh it. Revoke its links from the owner's conversation menu, reopen the link and verify the private thread remains. Keep account details, tokens and share URLs out of reports.
