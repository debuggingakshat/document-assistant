"""Resume compatible SEC filing imports without replacing cited chunks."""

import argparse
import logging
import math
from typing import Any

from sqlalchemy import Connection, insert, select, update

from app.config import settings
from app.database.engine import get_default_engine
from app.database.models import DocumentChunk, SourceDocument
from ingest import load_source_documents as catalog
from ingest.chunker import DocumentChunker
from ingest.embedder import GoogleEmbedder

logger = logging.getLogger(__name__)
sources = SourceDocument.__table__
chunks = DocumentChunk.__table__
Record = dict[str, Any]


def _validate_vector(vector: list[float]) -> None:
    if (
        vector is None
        or len(vector) != settings.embedding_dimensions
        or not all(math.isfinite(x) for x in vector)
        or not any(vector)
    ):
        raise ValueError("Invalid filing embedding")


def _existing(
    conn: Connection, doc: Record, expected: list[Record], *, lock: bool = False
) -> dict[int, Record]:
    query = select(
        chunks.c.id,
        chunks.c.chunk_index,
        chunks.c.chunk_text,
        chunks.c.metadata,
        chunks.c.token_count,
        chunks.c.embedding,
    ).where(chunks.c.document_id == doc["id"])
    if lock:
        query = query.with_for_update()
    found = {}
    for row in conn.execute(query).mappings():
        index = row["chunk_index"]
        if (
            index in found
            or not 0 <= index < len(expected)
            or row["chunk_text"] != expected[index]["chunk_text"]
        ):
            raise ValueError(
                f"Conflicting chunks for {doc['accession_number']}. Safe replacement required."
            )
        if row["embedding"] is not None:
            _validate_vector(row["embedding"])
            model = (row["metadata"] or {}).get("embedding_model")
            if model and model != settings.embedding_model:
                raise ValueError("Embedding model changed. Safe replacement required.")
        found[index] = dict(row)
    return found


def prepare_chunks(doc: Record, chunker: DocumentChunker) -> list[Record]:
    path = (doc["metadata"] or {}).get("markdown_path")
    if not path or catalog.read_markdown(path) != doc["content_md"]:
        raise ValueError(f"Source mismatch for {doc['accession_number']}")
    meta = {
        key: doc[key]
        for key in (
            "ticker",
            "company_name",
            "fiscal_year",
            "filing_type",
            "accession_number",
        )
    }
    expected = chunker.chunk_file(catalog.MARKDOWN_DIR / path, doc_meta=meta)
    if catalog.read_markdown(path) != doc["content_md"]:
        raise ValueError("Source changed during chunking")
    if not expected or any(
        c["chunk_index"] != i or not c["chunk_text"].strip() or c["token_count"] <= 0
        for i, c in enumerate(expected)
    ):
        raise ValueError("Expected nonempty chunks in contiguous order")
    return expected


def _ingest(
    doc: Record, chunker: DocumentChunker, embedder: GoogleEmbedder, test_one: bool
) -> None:
    expected = prepare_chunks(doc, chunker)
    target = expected[:1] if test_one else expected
    engine = get_default_engine()
    with engine.connect() as conn:
        prior = _existing(conn, doc, expected)
    missing = [
        c
        for i, c in enumerate(target)
        if i not in prior or prior[i]["embedding"] is None
    ]
    vectors = {}
    if missing:
        results = embedder.embed_batch([c["chunk_text"] for c in missing])
        for chunk, vector in zip(missing, results, strict=True):
            _validate_vector(vector)
            vectors[chunk["chunk_index"]] = vector

    # Serialize writers for this filing without holding a lock during provider calls.
    with engine.begin() as conn:
        current = (
            conn.execute(
                select(sources).where(sources.c.id == doc["id"]).with_for_update()
            )
            .mappings()
            .one()
        )
        if current != doc:
            raise ValueError("Filing changed during ingestion. Retry the import.")
        stored = _existing(conn, doc, expected, lock=True)
        changed = _write_chunks(conn, doc, target, stored, vectors)
        final = _existing(conn, doc, expected) if changed else stored
        if any(
            i not in final or final[i]["embedding"] is None for i in range(len(target))
        ):
            raise RuntimeError("Incomplete filing import")
    logger.info(
        "%s verified %d of %d chunks",
        doc["accession_number"],
        len(target),
        len(expected),
    )


def _write_chunks(
    conn: Connection,
    doc: Record,
    target: list[Record],
    stored: dict[int, Record],
    vectors: dict[int, list[float]],
) -> bool:
    additions = []
    updated = False
    for i, chunk in enumerate(target):
        old = stored.get(i)
        metadata = {**((old or {}).get("metadata") or {}), **chunk["metadata"]}
        values = {"metadata": metadata, "token_count": chunk["token_count"]}
        if old is None or old["embedding"] is None:
            if i not in vectors:
                raise ValueError("Chunks changed during ingestion. Retry the import.")
            values["embedding"] = vectors[i]
            metadata["embedding_model"] = settings.embedding_model
        if old is None:
            additions.append({**chunk, **values, "document_id": doc["id"]})
        elif (
            "embedding" in values
            or old["metadata"] != metadata
            or old["token_count"] != chunk["token_count"]
        ):
            updated = True
            conn.execute(update(chunks).where(chunks.c.id == old["id"]).values(values))
    for start in range(0, len(additions), 50):
        conn.execute(insert(chunks), additions[start : start + 50])
    return updated or bool(additions)


def run_pipeline(
    test_one: bool = False, ticker: str | None = None, limit: int | None = None
) -> None:
    if limit is not None and limit < 1:
        raise ValueError("Limit must be positive")
    query = (
        select(sources)
        .where(sources.c.metadata["retired_index"].as_string().is_(None))
        .order_by(
            sources.c.ticker, sources.c.fiscal_year.desc(), sources.c.accession_number
        )
    )
    if ticker:
        query = query.where(sources.c.ticker == ticker.upper())
    with get_default_engine().connect() as conn:
        docs = conn.execute(query.limit(1 if test_one else limit)).mappings().all()
    if not docs:
        raise ValueError("No matching source documents")
    chunker = DocumentChunker()
    embedder = GoogleEmbedder()
    for doc in docs:
        _ingest(dict(doc), chunker, embedder, test_one)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--test-one",
        action="store_true",
        help="Verify only the first chunk of one filing",
    )
    parser.add_argument("--ticker", help="Filter by company ticker")
    parser.add_argument("--limit", type=int, help="Limit the number of filings")
    run_pipeline(**vars(parser.parse_args()))


if __name__ == "__main__":
    main()
