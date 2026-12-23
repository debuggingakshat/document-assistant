"""Prepare and switch one SEC filing version at a time. Never delete old evidence."""

import argparse
import hashlib
import json
import struct
from uuid import UUID

from sqlalchemy import Connection, insert, select, text, update

from app.config import settings
from app.database.engine import get_default_engine
from ingest import pipeline
from ingest.embedder import EXPECTED_DIMENSIONS
from ingest.load_source_documents import read_filings
from ingest.pipeline import Record, chunks, sources


def _require_versioning(conn: Connection) -> None:
    # Check before spending provider quota or switching readers.
    if conn.dialect.name == "postgresql" and not conn.scalar(
        text("""
        SELECT to_regclass('uq_active_accession') IS NOT NULL
        AND EXISTS (
            SELECT 1 FROM pg_constraint WHERE conrelid = 'message_citations'::regclass
            AND confrelid = 'document_chunks'::regclass AND confdeltype = 'r' AND convalidated
        )
    """)
    ):
        raise RuntimeError("Apply the filing version migration before replacement")


def _document(conn: Connection, document_id: UUID) -> Record:
    row = (
        conn.execute(
            select(sources).where(sources.c.id == document_id).with_for_update()
        )
        .mappings()
        .one()
    )
    return dict(row)


def _snapshot(
    conn: Connection, doc: Record, count: int, legacy_model: str | None = None
) -> Record:
    """Bind recovery to the exact stored source, chunk IDs, metadata and float32 vectors."""
    if (
        count < 1
        or settings.embedding_provider != "google"
        or settings.embedding_dimensions != EXPECTED_DIMENSIONS
    ):
        raise ValueError("Expected a populated Google 768-dimensional index")
    rows = (
        conn.execute(
            select(
                chunks.c.id,
                chunks.c.chunk_index,
                chunks.c.chunk_text,
                chunks.c.token_count,
                chunks.c.metadata,
                chunks.c.embedding,
            )
            .where(chunks.c.document_id == doc["id"])
            .order_by(chunks.c.chunk_index)
            .with_for_update()
        )
        .mappings()
        .all()
    )
    if len(rows) != count:
        raise ValueError("Unexpected chunk count")
    digest = hashlib.sha256()
    metadata = dict(doc["metadata"] or {})
    metadata.pop("retired_index", None)
    source = {**doc, "metadata": metadata}
    source.pop("created_at", None)
    digest.update(json.dumps(source, sort_keys=True, default=str).encode())
    for i, row in enumerate(rows):
        if (
            row["chunk_index"] != i
            or not row["chunk_text"].strip()
            or row["token_count"] <= 0
        ):
            raise ValueError("Incomplete chunk sequence")
        model = (row["metadata"] or {}).get("embedding_model") or legacy_model
        if not model or model != settings.embedding_model:
            raise ValueError("Missing or incompatible embedding model")
        record = dict(row)
        vector = record.pop("embedding")
        pipeline._validate_vector(vector)
        digest.update(json.dumps(record, sort_keys=True, default=str).encode())
        digest.update(struct.pack(f"!{len(vector)}f", *vector))
    return {
        "count": count,
        "model": settings.embedding_model,
        "sha256": digest.hexdigest(),
    }


def _mark(conn: Connection, doc: Record, snapshot: Record | None) -> None:
    metadata = dict(doc["metadata"] or {})
    if snapshot is None:
        metadata.pop("retired_index")
    else:
        metadata["retired_index"] = snapshot
    conn.execute(
        update(sources).where(sources.c.id == doc["id"]).values(metadata=metadata)
    )


def _check_pair(current: Record, candidate: Record) -> None:
    if (current["metadata"] or {}).get("retired_index") is not None:
        raise ValueError("Expected current filing has already been retired")
    if any(
        current[k] != candidate[k]
        for k in (
            "accession_number",
            "ticker",
            "fiscal_year",
            "filing_type",
            "filing_date",
            "source_url",
        )
    ):
        raise ValueError("Replacement must identify the same SEC filing")


def prepare(
    current_id: UUID, expected_count: int, legacy_model: str | None = None
) -> UUID:
    """Validate the recovery source before consuming embedding quota."""
    engine = get_default_engine()
    with engine.begin() as conn:
        _require_versioning(conn)
        current = _document(conn, current_id)
        before = _snapshot(conn, current, expected_count, legacy_model)
    candidates = [
        d
        for d in read_filings()
        if d["accession_number"] == current["accession_number"]
    ]
    if len(candidates) != 1:
        raise ValueError("Expected one matching filing in the manifest")
    candidate = candidates[0]
    _check_pair(current, candidate)
    expected = pipeline.prepare_chunks(candidate, pipeline.DocumentChunker())
    embedder = pipeline.GoogleEmbedder()
    if (
        embedder.model_name != settings.embedding_model
        or embedder.dimensions != EXPECTED_DIMENSIONS
    ):
        raise ValueError("Unexpected embedding configuration")
    results = embedder.embed_batch([c["chunk_text"] for c in expected])
    vectors = dict(zip(range(len(expected)), results, strict=True))
    for vector in vectors.values():
        pipeline._validate_vector(vector)
    with engine.begin() as conn:
        current = _document(conn, current_id)
        _check_pair(current, candidate)
        if _snapshot(conn, current, expected_count, legacy_model) != before:
            raise ValueError("Source changed during preparation")
        candidate["metadata"]["retired_index"] = {"pending": True}
        new = dict(
            conn.execute(insert(sources).values(candidate).returning(sources))
            .mappings()
            .one()
        )
        pipeline._write_chunks(conn, new, expected, {}, vectors)
        stored = pipeline._existing(conn, new, expected)
        for i, chunk in enumerate(expected):
            row = stored.get(i)
            if (
                not row
                or row["token_count"] != chunk["token_count"]
                or row["embedding"] is None
                or struct.pack(f"!{EXPECTED_DIMENSIONS}f", *row["embedding"])
                != struct.pack(f"!{EXPECTED_DIMENSIONS}f", *vectors[i])
            ):
                raise ValueError("Incomplete or mismatched stored replacement")
        snapshot = _snapshot(conn, new, len(expected))
        _mark(conn, new, {**snapshot, "replaces": str(current_id), "previous": before})
        return new["id"]


def activate(current_id: UUID, target_id: UUID) -> None:
    """Switch to a checked candidate or restore a retained version atomically."""
    with get_default_engine().begin() as conn:
        _require_versioning(conn)
        locked = {key: _document(conn, key) for key in sorted({current_id, target_id})}
        current, target = locked[current_id], locked[target_id]
        _check_pair(current, target)
        saved = (target["metadata"] or {}).get("retired_index")
        if not saved or saved.get("replaces") != str(current_id):
            raise ValueError("Target does not replace the active version")
        previous = saved["previous"]
        if _snapshot(conn, current, previous["count"], previous["model"]) != previous:
            raise ValueError("Active version changed")
        restored = _snapshot(conn, target, saved["count"], saved["model"])
        if any(saved[k] != v for k, v in restored.items()):
            raise ValueError("Target version changed")
        _mark(
            conn,
            current,
            {**previous, "replaces": str(target_id), "previous": restored},
        )
        _mark(conn, target, None)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    stage = commands.add_parser("prepare")
    stage.add_argument("current", type=UUID)
    stage.add_argument("--expected-count", type=int, required=True)
    stage.add_argument(
        "--legacy-model", help="Independently verified model for untagged rows"
    )
    switch = commands.add_parser("activate")
    switch.add_argument("current", type=UUID)
    switch.add_argument("target", type=UUID)
    args = parser.parse_args()
    if args.action == "prepare":
        print(
            "Prepared version",
            prepare(args.current, args.expected_count, args.legacy_model),
        )
    else:
        activate(args.current, args.target)
        print("Activated", args.target, "retained", args.current)


if __name__ == "__main__":
    main()
