# Retrieval Engine — Document Assistant

The `app.retrieval` package provides hybrid retrieval over SEC 10-K document chunks stored in Supabase PostgreSQL. It combines Google embeddings with Postgres full-text keyword search, fuses candidate lists using **Reciprocal Rank Fusion (RRF)**, and expands neighboring chunks for financial context boundaries.

---

## Architecture & Pipeline Flow

```mermaid
flowchart TD
    Q[User Natural Language Query] --> EMB[Expanded query\nGoogle embedding]
    Q --> KW_BRANCH[Postgres Full-Text Search\nwebsearch_to_tsquery & ts_rank_cd]
    
    EMB -->|768-dim Vector| SEM_BRANCH[pgvector Cosine Search\ndc.embedding <=> query_vec]
    
    SEM_BRANCH -->|Top 20 Candidates| RRF[Reciprocal Rank Fusion\nk=40 with table and section boosts]
    KW_BRANCH -->|Top 20 Candidates| RRF
    
    RRF -->|Top 15 by default| RERANK[Financial feature reranking]
    RERANK -->|Top 5 by default| EXPAND{Neighbor Expansion\nexpand_neighbors=True}
    
    EXPAND -->|Fetch chunk-1 & chunk+1| DB_NEIGHBORS[(Supabase document_chunks)]
    DB_NEIGHBORS --> ASSEMBLE[Assemble Full Context & Citations]
    EXPAND -->|Single chunk text| ASSEMBLE
    
    ASSEMBLE --> OUT[list of RetrievedPassage]
```

---

## Step-by-Step Retrieval Pipeline

1. **Query expansion and embedding**

   The retriever expands unquoted financial terms once, preserving the original wording as a lexical alternative. EBITDA expands to earnings before interest, taxes, depreciation and amortization. The Google embedder encodes the semantic query while the keyword search runs.

2. **Parallel Hybrid DB Searches**:
   - **Semantic Search (`queries.search_semantic`)**: Executes `dc.embedding <=> CAST(:query_vec AS vector)` on non-null vectors. PostgreSQL chooses the plan.
   - **Keyword Full-Text Search (`queries.search_keyword`)**: Executes `dc.search_vector @@ websearch_to_tsquery('english', :query_text)` ranked with Cover Density Ranking (`ts_rank_cd`).
   - Text search preserves quoted phrases and numeric tokens. Below five strict hits, it can fill remaining slots with an OR search over up to eight distinct terms, excluding standalone numbers and FY labels. Strict hits stay first. Both branches break score ties by chunk ID.
   - Dynamic filters (`sd.ticker = :ticker`, `sd.fiscal_year = :fiscal_year`) are applied when specified.

3. **Reciprocal Rank Fusion (`fusion.reciprocal_rank_fusion`)**:
   - Scores each candidate across both ranked candidate lists using:
     $$\text{RRF}(d) = \sum_{m \in \{\text{semantic}, \text{keyword}\}} \frac{1}{k + \text{rank}_m(d)}$$
   - The retriever uses k=40. Tables receive a 1.10 multiplier and primary sections receive a 1.08 multiplier. Both apply when a table appears in a primary section.
   - The heuristic reranker takes the top 15 candidates by default. It combines normalized fusion score (85%) with year alignment, table and numeric features (15%) and returns the top five. Year boosts use the same fiscal parser as chat and skip multi-year ranges.

   - When a query names multiple covered issuers without a ticker filter, the reranker scores the full candidate pool. It reserves the best available hit per named issuer within the requested limit and fills remaining slots in rank order. This cannot recover an issuer missing from both search branches.

4. **Context Window Neighbor Expansion**:
   - Boundary-truncated tables or financial commentary often span adjacent chunks.
   - Each filing gets one batched lookup of distinct adjacent positions. Chunk zero requests only its successor. Missing neighbors are omitted.
   - The live source viewer uses `full_context_text`. Each side adds up to 3,200 characters of complete lines nearest the cited chunk. The owner stays intact. Saved history reloads the owner alone.
   - The model and citation validator use only `text` under its own `chunk_id`. A neighboring row requires a separate retrieval result with its own ID.

5. **Citation Generation**:
   - Constructs human-readable source citations matching Meridian Research standards:
     `"{company_name} ({ticker}) FY{fiscal_year} 10-K [{section_headings}]"`

---

## Default Configuration & Settings

| Parameter | Default | Location | Description |
| :--- | :--- | :--- | :--- |
| `embedding_model` | `gemini-embedding-001` | `app.config.settings` | Google embedding model |
| `embedding_dimensions` | `768` | `app.config.settings` | Dimensionality matching pgvector column `vector(768)` |
| `top_n` | `5` | `Retriever.retrieve()` | Final number of ranked passages returned |
| `candidate_limit` | `20` | `Retriever.retrieve()` | Number of candidates pulled from each search branch before RRF |
| `k` (RRF constant) | `40` | `fusion.DEFAULT_RRF_K` | Smoothing parameter used in chat |
| `expand_neighbors` | `True` | `Retriever.retrieve()` | Automatically fetches `chunk-1` and `chunk+1` context |

---

## Module Overview

- **[`models.py`](models.py)**: Pydantic schemas:
  - `RetrievedChunk`: Single search branch candidate with scores and metadata.
  - `FusedChunk`: RRF-merged candidate with reciprocal rank scores.
  - `RetrievedPassage`: Final passage with neighbor text and citation.
- **[`queries.py`](queries.py)**: Raw SQLAlchemy database execution for vector and full-text queries.
- **[`fusion.py`](fusion.py)**: Pure-Python RRF implementation with deterministic tie-breaking.
- **[`retriever.py`](retriever.py)**: Orchestrator service combining embedder, queries, fusion, and context assembly.

---

## Usage Example

```python
from app.retrieval import Retriever

# Initialize retriever (database and embedding service required)
retriever = Retriever()

# Run query with optional ticker and fiscal year filters
passages = retriever.retrieve(
    query="Apple revenue mix iPhone Services Mac 2024",
    ticker="AAPL",
    fiscal_year=2024,
    top_n=3,
    expand_neighbors=True,
)

for p in passages:
    print(f"[{p.citation_source}] Score: {p.rrf_score:.4f} (Table: {p.is_table})")
    print(p.full_context_text[:300])
```
