"""Disposable relational fixture. No application database or provider calls."""

import json
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select, update

from app.database.models import DocumentChunk, SourceDocument
from ingest import load_source_documents as catalog
from ingest import pipeline

chunks = DocumentChunk.__table__
sources = SourceDocument.__table__


@pytest.fixture
def store(tmp_path, monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TABLE source_documents (
            id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
            ticker TEXT, company_name TEXT, filing_type TEXT, filing_date TEXT,
            fiscal_year INTEGER, accession_number TEXT UNIQUE, source_url TEXT,
            content_md TEXT, metadata JSON, created_at DATETIME)""")
        conn.exec_driver_sql("""CREATE TABLE document_chunks (
            id TEXT PRIMARY KEY DEFAULT (lower(hex(randomblob(16)))),
            document_id TEXT, chunk_index INTEGER, chunk_text TEXT, token_count INTEGER,
            metadata JSON, embedding TEXT, UNIQUE(document_id, chunk_index))""")
    monkeypatch.setattr(catalog, "MARKDOWN_DIR", tmp_path)
    for module in (catalog, pipeline):
        monkeypatch.setattr(module, "get_default_engine", lambda: engine)
    manifest = tmp_path / "manifest.json"
    monkeypatch.setattr(catalog, "MANIFEST_PATH", manifest)
    filing = {
        "local_path": "test.md",
        "accession_number": "sample",
        "ticker": "AAPL",
        "report_date": "2024-09-28",
        "filing_date": "2024-11-01",
        "form": "10-K",
        "source_url": "https://www.sec.gov/sample",
    }
    manifest.write_text(json.dumps({"filings": [filing]}))
    (tmp_path / "test.md").write_text("sample")
    chunker = Mock()
    chunker.chunk_file.side_effect = lambda path, doc_meta: [
        {
            "chunk_index": i,
            "chunk_text": f"row {i}",
            "token_count": 2,
            "metadata": doc_meta,
        }
        for i in range(3)
    ]
    monkeypatch.setattr(pipeline, "DocumentChunker", lambda **kw: chunker)
    embedder = Mock()
    embedder.embed_batch.side_effect = lambda texts: [[1.0] * 768 for _ in texts]
    monkeypatch.setattr(pipeline, "GoogleEmbedder", lambda: embedder)
    yield engine, embedder, filing
    engine.dispose()


def rows(engine):
    with engine.connect() as conn:
        return conn.execute(
            select(chunks.c.id, chunks.c.chunk_index, chunks.c.metadata).order_by(
                chunks.c.chunk_index
            )
        ).all()


def test_partial_resume_and_complete_rerun(store):
    engine, embedder, _ = store
    catalog.load_source_documents()
    pipeline.run_pipeline(test_one=True)
    (first,) = rows(engine)
    pipeline.run_pipeline(test_one=True)
    pipeline.run_pipeline()
    saved = rows(engine)
    assert saved[0] == first
    assert [r.chunk_index for r in saved] == [0, 1, 2]
    pipeline.run_pipeline()
    assert rows(engine) == saved
    assert [call.args[0] for call in embedder.embed_batch.call_args_list] == [
        ["row 0"],
        ["row 1", "row 2"],
    ]


@pytest.mark.parametrize(
    "failure",
    [TimeoutError(), [], [[1.0]], [[float("nan")] * 768] * 2, [[0.0] * 768] * 2],
)
def test_embedding_failure_preserves_prior_work(store, failure):
    engine, embedder, _ = store
    catalog.load_source_documents()
    pipeline.run_pipeline(test_one=True)
    saved = rows(engine)
    embedder.embed_batch.side_effect = (
        failure if isinstance(failure, Exception) else lambda texts: failure
    )
    with pytest.raises((ValueError, TimeoutError)):
        pipeline.run_pipeline()
    assert rows(engine) == saved


@pytest.mark.parametrize(
    "problem", ["duplicate", "empty", "missing", "blank accession"]
)
def test_catalog_validates_before_writing(store, tmp_path, problem):
    engine, _, filing = store
    other = dict(filing, accession_number="second", local_path="other.md")
    if problem == "duplicate":
        other = filing
    elif problem == "empty":
        (tmp_path / "other.md").write_text("  ")
    elif problem == "blank accession":
        other = dict(filing, accession_number=" ")
    catalog.MANIFEST_PATH.write_text(json.dumps({"filings": [filing, other]}))
    with pytest.raises((ValueError, FileNotFoundError)):
        catalog.load_source_documents()
    with engine.connect() as conn:
        assert not conn.scalar(select(sources.c.id))


def test_metadata_refresh_and_conflicting_source(store, tmp_path):
    engine, embedder, filing = store
    catalog.load_source_documents()
    pipeline.run_pipeline()
    original = rows(engine)
    filing["filing_date"] = "2024-11-02"
    catalog.MANIFEST_PATH.write_text(json.dumps({"filings": [filing]}))
    with engine.begin() as conn:
        conn.execute(update(chunks).values(metadata={"custom": True}, token_count=1))
    catalog.load_source_documents()
    pipeline.run_pipeline()
    assert [r.id for r in rows(engine)] == [r.id for r in original]
    assert all(
        r.metadata["custom"] and r.metadata["ticker"] == "AAPL" for r in rows(engine)
    )
    assert embedder.embed_batch.call_count == 1
    (tmp_path / "test.md").write_text("changed")
    with pytest.raises(ValueError):
        catalog.load_source_documents()
    with pytest.raises(ValueError):
        pipeline.run_pipeline()
    with engine.connect() as conn:
        assert conn.execute(
            select(sources.c.content_md, sources.c.filing_date)
        ).one() == ("sample", "2024-11-02")
        assert conn.scalar(select(chunks.c.token_count)) == 2


def test_missing_middle_and_null_vector(store):
    engine, embedder, _ = store
    catalog.load_source_documents()
    pipeline.run_pipeline()
    original = rows(engine)
    with engine.begin() as conn:
        conn.execute(chunks.delete().where(chunks.c.chunk_index == 1))
        conn.execute(
            update(chunks).where(chunks.c.chunk_index == 2).values(embedding=None)
        )
    pipeline.run_pipeline()
    assert embedder.embed_batch.call_args.args[0] == ["row 1", "row 2"]
    repaired = rows(engine)
    assert (
        len(repaired) == 3 and repaired[0] == original[0] and repaired[2] == original[2]
    )


@pytest.mark.parametrize(
    "change",
    [
        {"chunk_text": "old text"},
        {"chunk_index": 9},
        {"metadata": {"embedding_model": "different"}},
    ],
)
def test_incompatible_import_stops_before_embedding(store, change):
    engine, embedder, _ = store
    catalog.load_source_documents()
    pipeline.run_pipeline(test_one=True)
    with engine.begin() as conn:
        conn.execute(update(chunks).values(**change))
    before = rows(engine)
    with pytest.raises(ValueError, match="replacement"):
        pipeline.run_pipeline()
    assert rows(engine) == before
    assert embedder.embed_batch.call_count == 1


def test_insert_failure_rolls_back_all_batches(store, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    engine, _, _ = store
    catalog.load_source_documents()
    chunker = Mock()
    chunker.chunk_file.return_value = [
        {"chunk_index": i, "chunk_text": str(i), "token_count": 1, "metadata": {}}
        for i in range(51)
    ]
    monkeypatch.setattr(pipeline, "DocumentChunker", lambda: chunker)
    with engine.begin() as conn:
        conn.exec_driver_sql("""CREATE TRIGGER interrupt BEFORE INSERT ON document_chunks
            WHEN NEW.chunk_index = 50 BEGIN SELECT RAISE(ABORT,'interrupted'); END""")
    with pytest.raises(IntegrityError, match="interrupted"):
        pipeline.run_pipeline()
    assert rows(engine) == []


def test_invalid_generated_positions(store, monkeypatch):
    engine, embedder, _ = store
    catalog.load_source_documents()
    chunker = Mock()
    monkeypatch.setattr(pipeline, "DocumentChunker", lambda: chunker)
    row = {"chunk_index": 0, "chunk_text": "text", "token_count": 1, "metadata": {}}
    for invalid in ([], [row, row], [dict(row, chunk_index=1)]):
        chunker.chunk_file.return_value = invalid
        with pytest.raises(ValueError, match="contiguous"):
            pipeline.run_pipeline()
    embedder.embed_batch.assert_not_called()
    assert rows(engine) == []


def test_catalog_changed_while_embedding(store):
    engine, embedder, _ = store
    catalog.load_source_documents()

    def change_during_provider_call(texts):
        with engine.begin() as conn:
            conn.execute(update(sources).values(company_name="New name"))
        return [[1.0] * 768 for _ in texts]

    embedder.embed_batch.side_effect = change_during_provider_call
    with pytest.raises(ValueError, match="changed during ingestion"):
        pipeline.run_pipeline()
    assert rows(engine) == []


def test_catalog_rejects_count_mismatch(store):
    engine, _, filing = store
    catalog.MANIFEST_PATH.write_text(
        json.dumps({"filings": [filing], "downloaded_count": 2, "converted_count": 1})
    )
    with pytest.raises(ValueError, match="incomplete"):
        catalog.load_source_documents()
    with engine.connect() as conn:
        assert not conn.scalar(select(sources.c.id))
