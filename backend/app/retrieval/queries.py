"""Database query operations for semantic and full-text keyword retrieval."""

import logging
import re
import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, text

from app.retrieval.comparison import Comparison
from app.retrieval.models import RetrievedChunk

logger = logging.getLogger(__name__)

# Common conversational and grammatical stopwords to exclude from keyword extraction
FTS_STOPWORDS = {
    "a", "about", "above", "after", "again", "against", "all", "am", "an", "and", "any", "are", "as",
    "at", "be", "because", "been", "before", "being", "below", "between", "both", "but", "by", "can",
    "could", "did", "do", "does", "doing", "down", "during", "each", "few", "for", "from", "further",
    "had", "has", "have", "having", "he", "her", "here", "hers", "herself", "him", "himself", "his",
    "how", "i", "if", "in", "into", "is", "it", "its", "itself", "just", "me", "more", "most", "my",
    "myself", "no", "nor", "not", "now", "of", "off", "on", "once", "only", "or", "other", "our",
    "ours", "ourselves", "out", "over", "own", "same", "she", "should", "so", "some", "such", "than",
    "that", "the", "their", "theirs", "them", "themselves", "then", "there", "these", "they", "this",
    "those", "through", "to", "too", "under", "until", "up", "very", "was", "we", "were", "what",
    "when", "where", "which", "while", "who", "whom", "why", "will", "with", "you", "your", "yours",
    "yourself", "yourselves", "please", "tell", "show", "explain", "describe", "give", "filing", "filings",
    "prove", "state", "say", "according", "evidence", "report", "reports", "document", "documents",
}


def extract_salient_keywords(query: str) -> list[str]:
    """Extract informative keyword tokens from a natural language user query."""
    tokens = re.findall(
        r'"[^"]+"|\b\d{1,3}(?:,\d{3})+(?:\.\d+)?\b|\b\d+\.\d+\b|\b[\w-]+\b',
        query.lower(),
    )
    return list(dict.fromkeys(
        token for token in tokens
        if token not in FTS_STOPWORDS and (len(token) > 1 or token.isdigit())
    ))


def _balanced_search(sql: str, comparison: Comparison, params: dict[str, Any], *, semantic: bool) -> str:
    """Give each requested filing a candidate before taking second hits."""
    params["issuers"] = sorted(comparison.tickers)
    scope = "ticker = ANY(:issuers)"
    if comparison.years:
        scope += " AND fiscal_year = ANY(:years)"
        params["years"] = list(comparison.years)
    partition = "ticker, fiscal_year" if comparison.over_time else "ticker"
    score = "distance ASC" if semantic else "rank DESC"
    return f"""
        SELECT * FROM ({sql}) AS candidates
        WHERE {scope}
        ORDER BY row_number() OVER (PARTITION BY {partition} ORDER BY {score}, id ASC),
                 {score}, id ASC
        LIMIT :limit
    """


def search_semantic(
    conn: Connection,
    query_embedding: Sequence[float],
    ticker: str | None = None,
    fiscal_year: int | None = None,
    limit: int = 20,
    comparison: Comparison | None = None,
) -> list[RetrievedChunk]:
    """Execute pgvector cosine distance search over document_chunks."""
    where_clauses: list[str] = ["dc.embedding IS NOT NULL"]
    params: dict[str, Any] = {
        "query_vec": str(list(query_embedding)),
        "limit": limit,
    }

    if ticker:
        where_clauses.append("sd.ticker = :ticker")
        params["ticker"] = ticker.upper()
    if fiscal_year is not None:
        where_clauses.append("sd.fiscal_year = :fiscal_year")
        params["fiscal_year"] = fiscal_year

    where_sql = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

    sql_str = f"""
        SELECT 
            dc.id,
            dc.document_id,
            dc.chunk_index,
            dc.chunk_text,
            dc.token_count,
            dc.metadata,
            sd.ticker,
            sd.company_name,
            sd.fiscal_year,
            sd.filing_type,
            sd.filing_date,
            sd.source_url,
            (dc.embedding <=> CAST(:query_vec AS vector)) AS distance
        FROM document_chunks dc
        JOIN source_documents sd ON dc.document_id = sd.id AND sd.metadata ->> 'retired_index' IS NULL
        {where_sql}
    """
    if comparison:
        sql_str = _balanced_search(sql_str, comparison, params, semantic=True)
    else:
        sql_str += " ORDER BY dc.embedding <=> CAST(:query_vec AS vector) ASC, dc.id ASC LIMIT :limit"

    rows = conn.execute(text(sql_str), params).mappings().fetchall()
    results: list[RetrievedChunk] = []

    for row in rows:
        dist = float(row["distance"])
        sim_score = max(0.0, 1.0 - dist)
        results.append(
            RetrievedChunk(
                id=row["id"],
                document_id=row["document_id"],
                chunk_index=row["chunk_index"],
                chunk_text=row["chunk_text"],
                token_count=row["token_count"],
                metadata=row["metadata"] or {},
                ticker=row["ticker"],
                company_name=row["company_name"],
                fiscal_year=row["fiscal_year"],
                filing_type=row["filing_type"],
                filing_date=row["filing_date"],
                source_url=row["source_url"],
                score=sim_score,
                search_type="semantic",
            )
        )

    logger.debug("Semantic search returned %d candidates", len(results))
    return results


def search_keyword(
    conn: Connection,
    query_text: str,
    ticker: str | None = None,
    fiscal_year: int | None = None,
    limit: int = 20,
    comparison: Comparison | None = None,
) -> list[RetrievedChunk]:
    """Execute Postgres full-text search with keyword extraction and fallback OR ranking."""
    clean_query = " ".join(query_text.split())
    if not clean_query:
        return []

    # Keep OR alternatives separate so common terms survive on both sides.
    groups = [[]]
    for part in re.split(r'("[^"]*"|\bOR\b)', clean_query):
        if part == "OR":
            groups.append([])
        else:
            groups[-1].extend(extract_salient_keywords(part))
    clauses = [" ".join(dict.fromkeys(group)) for group in groups if group]
    if not clauses:
        return []
    effective_query_text = " OR ".join(clauses)

    where_clauses: list[str] = [
        "dc.search_vector @@ websearch_to_tsquery('english', :query_text)"
    ]
    params: dict[str, Any] = {
        "query_text": effective_query_text,
        "limit": limit,
    }

    if ticker:
        where_clauses.append("sd.ticker = :ticker")
        params["ticker"] = ticker.upper()
    if fiscal_year is not None:
        where_clauses.append("sd.fiscal_year = :fiscal_year")
        params["fiscal_year"] = fiscal_year

    where_sql = f"WHERE {' AND '.join(where_clauses)}"

    sql_str = f"""
        SELECT 
            dc.id,
            dc.document_id,
            dc.chunk_index,
            dc.chunk_text,
            dc.token_count,
            dc.metadata,
            sd.ticker,
            sd.company_name,
            sd.fiscal_year,
            sd.filing_type,
            sd.filing_date,
            sd.source_url,
            ts_rank_cd(dc.search_vector, websearch_to_tsquery('english', :query_text)) AS rank
        FROM document_chunks dc
        JOIN source_documents sd ON dc.document_id = sd.id AND sd.metadata ->> 'retired_index' IS NULL
        {where_sql}
    """
    if comparison:
        sql_str = _balanced_search(sql_str, comparison, params, semantic=False)
    else:
        sql_str += " ORDER BY rank DESC, dc.id ASC LIMIT :limit"

    rows = conn.execute(text(sql_str), params).mappings().fetchall()
    # Fetch the full limit before de-duplication: strict hits can also top the OR list.
    terms = list(dict.fromkeys(
        term for group in groups for term in group
        if re.search(r"[a-z]", term) and not re.fullmatch(r"fy\d+", term)
    ))
    relaxed = " OR ".join(terms[:8])
    if len(rows) < min(5, limit) and len(terms) >= 2 and relaxed != effective_query_text:
        fallback = conn.execute(
            text(sql_str), {**params, "query_text": relaxed}
        ).mappings().fetchall()
        seen = {row["id"] for row in rows}
        rows = [*rows, *(row for row in fallback if row["id"] not in seen)][:limit]

    results: list[RetrievedChunk] = []
    for row in rows:
        results.append(
            RetrievedChunk(
                id=row["id"],
                document_id=row["document_id"],
                chunk_index=row["chunk_index"],
                chunk_text=row["chunk_text"],
                token_count=row["token_count"],
                metadata=row["metadata"] or {},
                ticker=row["ticker"],
                company_name=row["company_name"],
                fiscal_year=row["fiscal_year"],
                filing_type=row["filing_type"],
                filing_date=row["filing_date"],
                source_url=row["source_url"],
                score=float(row["rank"]),
                search_type="keyword",
            )
        )

    logger.debug("Keyword search returned %d candidates", len(results))
    return results[:limit]


def fetch_neighbor_chunks(
    conn: Connection,
    document_id: uuid.UUID,
    chunk_indices: Sequence[int],
) -> dict[int, str]:
    """Fetch chunk texts by document_id and chunk_index for context window expansion."""
    if not chunk_indices:
        return {}

    sql = text("""
        SELECT chunk_index, chunk_text
        FROM document_chunks
        WHERE document_id = :doc_id
          AND chunk_index = ANY(:indices);
    """)

    rows = conn.execute(
        sql,
        {"doc_id": document_id, "indices": list(chunk_indices)},
    ).fetchall()

    return {row[0]: row[1] for row in rows}
