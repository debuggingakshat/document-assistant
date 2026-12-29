# Contributing to Document Assistant

Use the [issue templates](https://github.com/debuggingakshat/document-assistant/issues/new/choose) for reproducible bugs and feature requests. For security concerns, follow [private reporting guidance](security-reporting.md). Use synthetic conversations and public filing references in issues and tests.

## Develop a change

1. Read the [project conventions](../../AGENTS.md) and the relevant [backend](../../backend/AGENTS.md) or [frontend](../../frontend/AGENTS.md) guide.
2. Work on a branch from the latest `main` in your fork. Keep the change focused. For a bug, include a failing example and explain how you verified the fix.
3. Follow the [clean checkout checks](reproducibility.md) for the affected service. They require no production credentials. Run `python3 .github/check_links.py` from the root for documentation changes after staging new files.
4. Open a pull request against `main`. Describe the user-visible effect, tests run and remaining limitations. For schema changes, include a reviewed migration and a recovery plan. Explain any new runtime dependency using the project conventions.

Use local fixtures for routine checks. Keep environment files, downloaded filings, private chat data and benchmark reports out of Git. Keep [held-out cases](../../README.md#evaluation) separate from tuning. Live checks use provider quota and need an isolated test environment.

For UI changes, include the browser and viewport you checked. Crop or redact account details before sharing screenshots.
