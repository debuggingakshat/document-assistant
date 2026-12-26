"""Local, versioned reports for the read-only filing benchmark."""

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import Engine, text

from app.retrieval.fusion import DEFAULT_RRF_K
from app.retrieval.retriever import Retriever

BASELINE_K = 60
CANDIDATE_LIMIT = 20
BACKEND = Path(__file__).resolve().parents[1]


def corpus_revision(engine: Engine) -> dict:
    """Fingerprint the indexed rows without copying filing content or vectors into reports."""
    statement = text("""
        SELECT d.accession_number, d.ticker, d.fiscal_year, d.filing_type,
               md5(d.content_md), c.revision, c.chunks, c.embedded
        FROM source_documents d
        LEFT JOIN (
            SELECT document_id, count(*) AS chunks, count(embedding) AS embedded,
                   md5(string_agg(md5(jsonb_build_array(
                       id, chunk_index, chunk_text, metadata, embedding::text
                   )::text), '' ORDER BY chunk_index, id)) AS revision
            FROM document_chunks GROUP BY document_id
        ) c ON c.document_id = d.id
        WHERE d.metadata ->> 'retired_index' IS NULL
        ORDER BY d.accession_number
    """)
    with engine.connect() as conn:
        rows = [tuple(row) for row in conn.execute(statement)]
    if not rows or any(not row[6] for row in rows):
        raise ValueError("Missing filings or unindexed documents")
    return {
        "revision": hashlib.sha256(json.dumps(rows).encode()).hexdigest(),
        "accessions": [r[0] for r in rows],
        "chunks": sum(r[6] for r in rows),
        "embedded": sum(r[7] for r in rows),
    }


def run_metadata(retriever: Retriever) -> dict:
    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=BACKEND, text=True).strip()

    return {
        "schema_version": 1,
        "limitations": [
            "Only the first matching ranked chunk through position five counts.",
            "Exact evidence can miss alternate formatting and split rows.",
            "Validator fixtures measure synthetic behavior. Answer grades require review.",
        ],
        "started_utc": datetime.now(UTC).isoformat(),
        "commit": git("rev-parse", "HEAD"),
        "dirty": bool(git("status", "--porcelain", "--", ".")),
        "corpus": corpus_revision(retriever.engine),
        "settings": {
            "embedding_model": retriever.embedder.model_name,
            "dimensions": retriever.embedder.dimensions,
            "reranker": type(retriever.reranker).__name__,
            "rrf_weight": retriever.reranker.rrf_weight,
            "feature_weight": retriever.reranker.cross_weight,
            "chat_rrf_k": DEFAULT_RRF_K,
            "table_boost": 1.10,
            "section_boost": 1.08,
            "raw_rrf_k": BASELINE_K,
            "candidates_per_branch": CANDIDATE_LIMIT,
            "rerank_pool": 15,
            "top_n": 5,
            "expand_neighbors": False,
        },
    }


def save_run(report: dict, directory: Path = BACKEND / "benchmark-runs") -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex}.json"
    payload = json.dumps(report, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as out:
        out.write(payload + "\n")
    return path
