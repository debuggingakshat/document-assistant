# Release notes

## Unreleased

These changes are on the main branch. Deployment and production acceptance are tracked separately.

### For analysts

- Inspect a citation against the passage it came from. The app withholds drafts that fail citation checks. Confirm the year, unit and interpretation in the original filing.
- Create a public snapshot for one turn or a whole conversation. [Revoke its links](docs/architecture.md#sharing-and-privacy) without deleting the private thread.
- Recover saved conversation history after a stream interruption. Copy financial tables with their figures and signs preserved.

### For operators

- Check database readiness separately from process health. Follow the [release checks](docs/guides/deployment.md#release-checks) when updating the API and frontend.
- Review [database migrations](backend/README.md#database-migrations) before upgrading. Resolve duplicate chunk positions before applying the unique constraint. Use the [filing replacement workflow](data/README.md#resuming-an-import) to retain cited versions.
- Run the [offline checks](docs/guides/reproducibility.md) before publishing. The [evaluation results](README.md#evaluation) measure retrieval on small question sets. A provider interruption left answer accuracy unscored.
