# Frontend setup

This project uses a Vite + React SPA because the frontend is an internal tool that mainly needs fast iteration, authenticated app flows, and a clean connection to the FastAPI backend. We do not need the extra server-rendering, SEO, or full-stack routing features that Next.js is optimized for.

See the [clean checkout guide](reproducibility.md) for versions and offline checks.

## Run

```bash
cd frontend
pnpm install --frozen-lockfile
cp .env.example .env  # Fill in the API URL and public Supabase settings
pnpm dev
```

## Check

```bash
pnpm exec tsc --noEmit
pnpm lint
pnpm build
```
