# Filing retrieval

[Retriever](retriever.py) expands the question into semantic and keyword inputs with [financial query rules](expansion.py). It runs two [SQL searches](queries.py) concurrently. Both exclude retired filing versions and apply supplied filters. If a version switches during search, the retriever checks overlapping filing identities before fusion.

## Candidate search

| Branch | Matching and ordering | Index role |
| --- | --- | --- |
| Semantic | Embed the expanded question with `gemini-embedding-001` at 768 dimensions. Order by pgvector cosine distance (`<=>`) ascending, then chunk ID. Smaller distance means closer direction. | [HNSW](../../alembic/versions/a2a304490b43_update_embedding_to_768_dim.py) uses `vector_cosine_ops`. This graph supports approximate nearest-neighbor search and can miss an exact nearest neighbor. |
| Keyword | Parse terms with English `websearch_to_tsquery`, filter with `@@`, then sort by `ts_rank_cd` descending and chunk ID. A sparse result set can trigger a broader OR query that appends unseen hits. | The [GIN index](../../alembic/versions/0c80fe9acb32_initial_schema.py) maps lexemes to rows. PostgreSQL computes the cover-density score for matches separately. |

For nonzero vectors, cosine distance is one minus cosine similarity. The scale of that distance differs from the keyword score. Fusion uses positions so the two scores need no shared units. The PostgreSQL planner chooses the execution plan. An index definition alone cannot establish which scan ran.

## Selection

1. The default search asks each branch for up to 20 candidates. [Reciprocal rank fusion](fusion.py) groups by chunk ID. Each list contributes `1 / (40 + rank)` using one-based ranks. A missing hit contributes zero. A chunk ranked first and third scores `1/41 + 1/43` before boosts.
2. Table metadata multiplies the sum by 1.10. Matching section headings such as Item 7, Item 8, financial statements or results of operations multiply it by 1.08. Both can apply. The [public benchmark runner’s baseline](../../../docs/guides/retrieval-benchmark.md#public-evaluation-tools) uses a separate unboosted k of 60.
3. The ordinary reranking pool has up to `max(3 × top_n, 15)` entries. For an unfiltered multi-issuer comparison the retriever keeps the full fused pool and prioritizes issuer representation when choosing final hits.
4. [FinancialCrossEncoderReranker](reranker.py) is a deterministic heuristic. Historical BGE cross-encoder descriptions do not apply to this code. It divides each boosted score by the largest in the pool and combines 85% of that value with 15% of a feature score. Features add 0.35 for a matching filing year, 0.20 for the requested year in text, 0.25 for a table and 0.20 for at least three financial number matches. The resulting score is relative to the pool.

For searches filtered to one ticker and fiscal year with more than one result requested, the first five keyword candidates can supply one exact table row. Its complete label must appear in the question with at least three distinct salient terms and the row must have a numeric cell for the requested year. This separates a purchase amount from a longer row qualified by net proceeds. If needed, the retriever admits that candidate beyond the ordinary pool and reserves the last result for it when reranking would exclude it. This uses the existing search results without another query.

## Passage boundaries

The default output is up to five [passages](models.py). Chat, follow-up searches and benchmarks skip adjacent chunks. A diagnostic caller can explicitly set `expand_neighbors=True` to inspect surrounding text from the same document. Only the selected chunk's own text is citable under its ID. [Table unit recovery](table_units.py) can use stored filing Markdown to identify a scale. The [validator](../grounding/README.md) checks quotations against the owning chunk.

Run offline tests from `backend/` with `uv run --locked --group ingest pytest -m "not integration" tests/retrieval`. A live search requires a populated database and embedding credentials.
