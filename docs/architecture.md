# Document Assistant architecture

[Meridian Research](../README.md) answers questions about a fixed catalog of SEC annual filings. The client brief describes the intended product. This guide follows the implementation. The original Railway and OpenAI plan predates the Vercel, Render and Gemini deployment. The backend manifest still includes OpenAI dependencies. The [model factory](../backend/app/assistant/model.py) uses Google.

## Service boundaries

```mermaid
flowchart LR
    UI[React on Vercel] -->|Email sign-in| Auth[Supabase Auth]
    UI -->|JSON or chat stream request| API[FastAPI on Render]
    API -->|Check user| Auth
    API -->|History, search and saves| DB[(Supabase Postgres)]
    API -->|Query embeddings and generation| G[Google Gemini]
    SEC[SEC filings] --> Import[Local conversion and import]
    Import -->|Embed passages| G
    Import -->|Filing versions and chunks| DB
```

The browser uses public Supabase settings. Private API calls carry a bearer token. [Authentication](../backend/app/auth/dependencies.py) identifies the caller and the [chat API](../backend/app/api/chat.py) scopes access to their data. The demo accepts email sign-in across domains. The public snapshot route is a separate read path. See [sharing and revocation](#sharing-and-privacy).

## From filing to index

1. The [catalog](../data/filings.json) pins original filing URLs, report and filing dates, accessions and checksums. A report can be filed in the calendar year after its fiscal period ends.
2. Follow the [data guide](../data/README.md) to download HTML and convert it to Markdown. A fresh clone omits both payloads and generated manifests. The converter uses the ingestion dependency group.
3. [Chunking](../backend/ingest/chunker.py) retains headings and represents financial cells with row and column labels. The local token budget uses tiktoken. [Embeddings](../backend/ingest/embedder.py) come from Google, so provider token counts can differ.
4. The importer writes source documents and chunks with 768-dimensional vectors. [Migrations](../backend/README.md#database-migrations) manage the schema. Changing the embedding model requires a compatible index and regenerated vectors even if the dimensions stay the same. Use the [replacement procedure](../data/README.md#resuming-an-import) to preserve old citations.

## From question to answer

| Step | What happens | Implementation |
| --- | --- | --- |
| Submit | The client posts to `/chat/stream`. A retry of an interrupted submission reuses its request ID. Intentional regeneration gets a new ID. | [Stream hook](../frontend/src/lib/useChatStream.ts) |
| Route | Recent turns can resolve a follow-up. A general finance question can skip filing retrieval. | [Orchestrator](../backend/app/chat/orchestrator.py) |
| Search | Keyword and cosine searches run concurrently. Rank fusion and heuristic reranking select passages. | [Retrieval](../backend/app/retrieval/README.md) |
| Draft | PydanticAI requests structured output from Gemini. Filing tools can fetch additional evidence within a budget. | [Assistant](../backend/app/assistant/README.md) |
| Check | The validator checks the draft against passages registered for the turn. A failed strict check withholds the draft. | [Grounding](../backend/app/grounding/README.md) |
| Save and deliver | The server commits the turn before sending answer text. Progress events can arrive earlier. | [Turn transactions](../backend/app/database/turns.py) and [stream parser](../frontend/src/lib/chatProtocol.ts) |

## State and recovery

PostgreSQL stores profiles, threads, messages, citation references and public snapshots alongside the indexed corpus. See the [models](../backend/app/database/models/__init__.py) and [migration guide](../backend/README.md#database-migrations). A confirmed prompt edit can replace later turns. A failed transaction leaves the prior conversation intact. A dropped connection after commit can hide a successful save, so reload history before resubmitting.

For local checks use the [reproducibility guide](guides/reproducibility.md). For service settings and readiness use the [deployment guide](guides/deployment.md). The [evaluation](../README.md#evaluation) separates retrieval hits from answer review.

## Sharing and privacy

**Create public link** makes a fixed snapshot. Anyone with the link can read it without signing in. Sharing one turn includes that question, the selected answer and its citations. Sharing the conversation includes every question with its displayed answer and citations.

Review the text for sensitive information first. Later edits leave the snapshot unchanged. Choose **Revoke all links** in the conversation menu to disable every link for that thread while keeping the private conversation. Readers can still keep copies they already saved.
