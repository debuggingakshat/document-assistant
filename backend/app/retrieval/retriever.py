"""High-level Retriever service combining embedding, hybrid search, RRF, heuristic reranking, and neighbor expansion."""

import concurrent.futures
import logging
import re
import uuid

from sqlalchemy import Engine, text

from app.database.engine import get_default_engine
from app.issuers import covered_tickers
from app.retrieval.expansion import expand_financial_query, filing_keywords
from app.retrieval.fusion import reciprocal_rank_fusion
from app.retrieval.models import FusedChunk, RetrievedChunk, RetrievedPassage
from app.retrieval.queries import (
    extract_salient_keywords,
    fetch_neighbor_chunks,
    search_keyword,
    search_semantic,
)
from app.retrieval.reranker import FinancialCrossEncoderReranker
from app.retrieval.table_units import table_units
from ingest.embedder import GoogleEmbedder

logger = logging.getLogger(__name__)


# Optional diagnostic context must never truncate the citable owner.
NEIGHBOR_CHARS = 3200


def _context(chunk: RetrievedChunk, cache: dict[tuple[uuid.UUID, int], str]) -> str:
    index = chunk.chunk_index
    before = cache.get((chunk.document_id, index - 1), "")
    after = cache.get((chunk.document_id, index + 1), "")
    # Drop a partial boundary line rather than display a truncated financial value.
    if len(before) > NEIGHBOR_CHARS:
        before = before[-NEIGHBOR_CHARS - 1 :].partition("\n")[2]
    if len(after) > NEIGHBOR_CHARS:
        after = after[: NEIGHBOR_CHARS + 1].rpartition("\n")[0]
    if not before and not after:
        return chunk.chunk_text
    parts = [f"[... Chunk {index} ...]\n{chunk.chunk_text}"]
    if before:
        parts.insert(0, f"[... Previous Chunk {index - 1} ...]\n{before}")
    if after:
        parts.append(f"[... Next Chunk {index + 1} ...]\n{after}")
    return "\n\n".join(parts)


def _exact_table_hit(
    query: str, year: int, candidates: list[RetrievedChunk]
) -> uuid.UUID | None:
    """Find a specific requested line item among the strongest keyword hits."""
    question = query.casefold()
    for chunk in candidates[:5]:
        if not chunk.metadata.get("is_table") or chunk.fiscal_year != year:
            continue
        for cell in re.split(r"\. |\n", chunk.chunk_text):
            label, sep, value = cell.partition(f", {year} = ")
            if not sep or not re.fullmatch(r"\(?\$?\d[\d,]*(?:\.\d+)?\)?\.?", value.strip()):
                continue
            label = label.strip().casefold()
            if label not in question or len(extract_salient_keywords(label)) < 3:
                continue
            # A longer qualified measure (e.g. net of proceeds) is a different row.
            if re.search(rf"(?<!\w)(?<!net ){re.escape(label)}(?!\w|,?\s+net\b)", question):
                return chunk.id
    return None


def _comparison_hits(
    ranked: list[FusedChunk], issuers: set[str], limit: int
) -> list[FusedChunk]:
    """Reserve the best available hit per named issuer, then keep rank order."""
    selected: set[int] = set()
    remaining = issuers.copy()
    for index, item in enumerate(ranked):
        if len(selected) >= limit:
            break
        if item.chunk.ticker in remaining:
            selected.add(index)
            remaining.remove(item.chunk.ticker)
    for index in range(len(ranked)):
        if len(selected) >= limit:
            break
        selected.add(index)
    return [ranked[index] for index in sorted(selected)]


class Retriever:
    """Hybrid search retriever over SEC 10-K document chunks with two-stage heuristic re-ranking."""

    def __init__(
        self,
        embedder: GoogleEmbedder | None = None,
        engine: Engine | None = None,
        max_workers: int = 2,
        reranker: FinancialCrossEncoderReranker | None = None,
    ) -> None:
        self.embedder = embedder or GoogleEmbedder()
        self.engine = engine or get_default_engine()
        self.max_workers = max_workers
        self.reranker = reranker or FinancialCrossEncoderReranker()

    def retrieve(
        self,
        query: str,
        ticker: str | None = None,
        fiscal_year: int | None = None,
        top_n: int = 5,
        candidate_limit: int = 20,
        expand_neighbors: bool = False,
    ) -> list[RetrievedPassage]:
        """Perform end-to-end hybrid retrieval with query expansion, RRF, heuristic reranking, and context expansion.

        Runs full-text keyword search and semantic embedding + vector search concurrently,
        fuses candidates with domain-weighted RRF, and applies a heuristic re-ranker.

        Args:
            query: User's natural language question or search phrase.
            ticker: Optional ticker filter (e.g. 'AAPL'). Case-insensitive.
            fiscal_year: Optional fiscal year filter (e.g. 2024).
            top_n: Number of final passages to return (default 5).
            candidate_limit: Candidates fetched from each search branch before RRF (default 20).
            expand_neighbors: Whether to fetch chunk-1 and chunk+1 for contextual boundary expansion.

        Returns:
            Ranked list of RetrievedPassage objects.
        """
        clean_query = " ".join(query.split())
        if not clean_query:
            return []

        # 0. Query Expansion: Enrich with official SEC GAAP line-item synonyms
        expanded_semantic_q, effective_kw_query = expand_financial_query(clean_query)

        keywords = filing_keywords(clean_query, effective_kw_query)

        def _run_keyword_branch() -> list[RetrievedChunk]:
            with self.engine.connect() as conn:
                return search_keyword(
                    conn=conn,
                    query_text=keywords,
                    ticker=ticker,
                    fiscal_year=fiscal_year,
                    limit=candidate_limit,
                )

        def _run_semantic_branch() -> list[RetrievedChunk]:
            # Embedding call runs concurrently with keyword I/O
            query_vec = self.embedder.embed_text(expanded_semantic_q)
            with self.engine.connect() as conn:
                return search_semantic(
                    conn=conn,
                    query_embedding=query_vec,
                    ticker=ticker,
                    fiscal_year=fiscal_year,
                    limit=candidate_limit,
                )

        # 1. Execute keyword search and semantic search concurrently
        with concurrent.futures.ThreadPoolExecutor(
            max_workers=self.max_workers
        ) as executor:
            fut_keyword = executor.submit(_run_keyword_branch)
            fut_semantic = executor.submit(_run_semantic_branch)
            keyword_candidates = fut_keyword.result()
            semantic_candidates = fut_semantic.result()

        # Parallel searches may straddle a filing switch. Never fuse two versions.
        by_filing: dict[tuple[str, int, str], set[uuid.UUID]] = {}
        for hit in [*keyword_candidates, *semantic_candidates]:
            key = (hit.ticker, hit.fiscal_year, hit.filing_type)
            by_filing.setdefault(key, set()).add(hit.document_id)
        overlapping = [doc for ids in by_filing.values() if len(ids) > 1 for doc in ids]
        if overlapping:
            with self.engine.connect() as conn:
                retired = set(conn.scalars(text(
                    "SELECT id FROM source_documents WHERE id = ANY(:ids) "
                    "AND metadata ->> 'retired_index' IS NOT NULL"
                ), {"ids": overlapping}))
            keyword_candidates = [c for c in keyword_candidates if c.document_id not in retired]
            semantic_candidates = [c for c in semantic_candidates if c.document_id not in retired]

        # A comparison issuer can be crowded out before reranking.
        issuers = covered_tickers(clean_query)
        comparison = not ticker and len(issuers) > 1
        # A single-branch exact row can otherwise fall outside even the reranking pool.
        exact = None
        if ticker and fiscal_year and top_n > 1:
            exact = _exact_table_hit(clean_query, fiscal_year, keyword_candidates)
        pool = max(top_n * 3, 20)
        # Even matching branches can bury numeric evidence at the end of the default page.
        # A label-only hit can have half the fused score of a generic passage
        # shared by both branches. Rerank the union when the candidates differ.
        divergent = bool(semantic_candidates and keyword_candidates) and (
            {c.id for c in semantic_candidates} != {c.id for c in keyword_candidates}
        )
        all_hits = len(semantic_candidates) + len(keyword_candidates)
        rerank_limit = max(pool, min(all_hits, 40)) if divergent else pool
        fused_candidates: list[FusedChunk] = reciprocal_rank_fusion(
            semantic_results=semantic_candidates,
            keyword_results=keyword_candidates,
            table_boost=1.10,
            item_boost=1.08,
            top_n=all_hits if comparison or exact else rerank_limit,
        )

        if not fused_candidates:
            return []

        if exact:
            # Preserve the ordinary pool and admit at most one additional candidate.
            overflow = fused_candidates[pool:]
            fused_candidates = fused_candidates[:pool] + [
                hit for hit in overflow if hit.chunk.id == exact
            ]

        reranked_candidates = self.reranker.rerank(
            query=clean_query,
            candidates=fused_candidates,
            top_n=len(fused_candidates) if comparison or exact else top_n,
        )
        if comparison:
            reranked_candidates = _comparison_hits(reranked_candidates, issuers, top_n)
        elif exact:
            selected = reranked_candidates[:top_n]
            if not any(hit.chunk.id == exact for hit in selected):
                selected[-1] = next(hit for hit in reranked_candidates if hit.chunk.id == exact)
            reranked_candidates = selected

        passages: list[RetrievedPassage] = []
        neighbor_cache: dict[tuple[uuid.UUID, int], str] = {}
        # Batch only the final table candidates, never the whole search result.
        document_ids = {
            item.chunk.document_id for item in reranked_candidates
            if item.chunk.metadata.get("is_table") and " = " in item.chunk.chunk_text
        }
        scales = {}
        if document_ids or (expand_neighbors and reranked_candidates):
            with self.engine.connect() as conn:
                if expand_neighbors:
                    doc_to_indices: dict[uuid.UUID, set[int]] = {}
                    for item in reranked_candidates:
                        c = item.chunk
                        positions = doc_to_indices.setdefault(c.document_id, set())
                        positions.add(c.chunk_index + 1)
                        if c.chunk_index > 0:
                            positions.add(c.chunk_index - 1)

                    for doc_id, indices in doc_to_indices.items():
                        res = fetch_neighbor_chunks(
                            conn=conn, document_id=doc_id, chunk_indices=sorted(indices)
                        )
                        for c_idx, c_txt in res.items():
                            neighbor_cache[(doc_id, c_idx)] = c_txt

                if document_ids:
                    rows = conn.execute(
                        text("SELECT id, content_md FROM source_documents WHERE id = ANY(:ids)"),
                        {"ids": list(document_ids)},
                    )
                    scales = {doc_id: table_units(markdown) for doc_id, markdown in rows}

        for item in reranked_candidates:
            chunk = item.chunk
            meta = chunk.metadata or {}
            headings = meta.get("headings", [])
            is_table = bool(meta.get("is_table", False))

            # Build citation string
            section_label = (
                " > ".join(headings) if headings else f"Chunk {chunk.chunk_index}"
            )
            citation = (
                f"{chunk.company_name} ({chunk.ticker}) FY{chunk.fiscal_year} {chunk.filing_type} "
                f"[{section_label}]"
            )

            passages.append(
                RetrievedPassage(
                    chunk_id=chunk.id,
                    accession_number=meta.get("accession_number"),
                    document_id=chunk.document_id,
                    ticker=chunk.ticker,
                    company_name=chunk.company_name,
                    fiscal_year=chunk.fiscal_year,
                    filing_type=chunk.filing_type,
                    filing_date=chunk.filing_date,
                    source_url=chunk.source_url,
                    page=meta.get("page"),
                    chunk_index=chunk.chunk_index,
                    text=chunk.chunk_text,
                    full_context_text=_context(chunk, neighbor_cache),
                    rrf_score=item.rrf_score,
                    headings=headings,
                    is_table=is_table,
                    citation_source=citation,
                    table_units=scales.get(chunk.document_id, {}),
                )
            )

        logger.info("Retrieved and reranked %d passages", len(passages))
        return passages

    async def retrieve_async(
        self,
        query: str,
        ticker: str | None = None,
        fiscal_year: int | None = None,
        top_n: int = 5,
        candidate_limit: int = 20,
        expand_neighbors: bool = False,
    ) -> list[RetrievedPassage]:
        """Asynchronous wrapper for retrieve() to prevent event loop blocking."""
        import asyncio

        return await asyncio.to_thread(
            self.retrieve,
            query=query,
            ticker=ticker,
            fiscal_year=fiscal_year,
            top_n=top_n,
            candidate_limit=candidate_limit,
            expand_neighbors=expand_neighbors,
        )
