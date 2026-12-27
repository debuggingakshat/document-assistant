"""Unit tests for Retriever class using mocks."""

import uuid
from unittest.mock import MagicMock, patch

import pytest

from app.retrieval.models import RetrievedChunk
from app.retrieval.retriever import Retriever


class MockEmbedder:
    """Mock embedder returning fixed 768-dim vector without loading ML models."""

    def embed_text(self, text: str) -> list[float]:
        return [0.01] * 768


def _sample_chunk(
    doc_id: uuid.UUID,
    chunk_index: int = 5,
    headings: list[str] | None = None,
    is_table: bool = False,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=uuid.uuid4(),
        document_id=doc_id,
        chunk_index=chunk_index,
        chunk_text=f"Content for chunk {chunk_index}.",
        token_count=20,
        source_url="https://www.sec.gov/Archives/edgar/data/1/2/report.htm",
        metadata={
            "page": 7,
            "headings": headings or ["Item 7. MD&A", "Results of Operations"],
            "is_table": is_table,
        },
        ticker="AAPL",
        company_name="Apple Inc.",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        score=0.9,
        search_type="semantic",
    )


def test_retriever_empty_query() -> None:
    """Empty query string returns empty result without hitting DB."""
    retriever = Retriever(embedder=MockEmbedder(), engine=MagicMock())
    assert retriever.retrieve("") == []
    assert retriever.retrieve("   ") == []


@patch("app.retrieval.retriever.fetch_neighbor_chunks")
@patch("app.retrieval.retriever.search_keyword")
@patch("app.retrieval.retriever.search_semantic")
def test_retriever_end_to_end_flow(
    mock_search_sem: MagicMock,
    mock_search_kw: MagicMock,
    mock_fetch_neighbors: MagicMock,
) -> None:
    """Retriever properly orchestrates embedding, DB searches, RRF, and neighbor expansion."""
    doc_id = uuid.uuid4()
    candidate = _sample_chunk(doc_id=doc_id, chunk_index=5, is_table=True)

    mock_search_sem.return_value = [candidate]
    mock_search_kw.return_value = [candidate]
    mock_fetch_neighbors.return_value = {
        4: "Preceding context about sales.",
        6: "Succeeding context about operating income.",
    }

    mock_engine = MagicMock()
    # mock context manager for engine.connect()
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    retriever = Retriever(embedder=MockEmbedder(), engine=mock_engine)
    results = retriever.retrieve(
        query="Apple revenue 2024",
        ticker="AAPL",
        fiscal_year=2024,
        top_n=1,
        expand_neighbors=True,
    )

    assert len(results) == 1
    p = results[0]
    assert p.ticker == "AAPL"
    assert p.fiscal_year == 2024
    assert p.is_table is True
    assert p.page == 7
    assert p.source_url == "https://www.sec.gov/Archives/edgar/data/1/2/report.htm"
    assert "Item 7. MD&A" in p.headings
    assert "Apple Inc. (AAPL) FY2024 10-K" in p.citation_source

    # Check neighbor expansion included in full_context_text
    assert "Preceding context about sales." in p.full_context_text
    assert "Content for chunk 5." in p.full_context_text
    assert "Succeeding context about operating income." in p.full_context_text


@patch("app.retrieval.retriever.fetch_neighbor_chunks")
@patch("app.retrieval.retriever.search_keyword")
@patch("app.retrieval.retriever.search_semantic")
def test_retriever_without_neighbor_expansion(
    mock_search_sem: MagicMock,
    mock_search_kw: MagicMock,
    mock_fetch_neighbors: MagicMock,
) -> None:
    """When expand_neighbors=False, neighbor queries are skipped."""
    doc_id = uuid.uuid4()
    candidate = _sample_chunk(doc_id=doc_id, chunk_index=5)

    mock_search_sem.return_value = [candidate]
    mock_search_kw.return_value = []

    mock_engine = MagicMock()
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    retriever = Retriever(embedder=MockEmbedder(), engine=mock_engine)
    results = retriever.retrieve(
        query="Apple revenue",
        expand_neighbors=False,
    )

    assert len(results) == 1
    p = results[0]
    assert p.full_context_text == candidate.chunk_text
    mock_fetch_neighbors.assert_not_called()


@pytest.mark.anyio
@patch("app.retrieval.retriever.search_keyword")
@patch("app.retrieval.retriever.search_semantic")
async def test_retriever_async_flow(
    mock_search_sem: MagicMock,
    mock_search_kw: MagicMock,
) -> None:
    """Retriever.retrieve_async executes asynchronously and returns expected passages."""
    doc_id = uuid.uuid4()
    candidate = _sample_chunk(doc_id=doc_id, chunk_index=5)
    mock_search_sem.return_value = [candidate]
    mock_search_kw.return_value = [candidate]

    mock_engine = MagicMock()
    mock_conn = MagicMock()
    mock_engine.connect.return_value.__enter__.return_value = mock_conn

    retriever = Retriever(embedder=MockEmbedder(), engine=mock_engine)
    results = await retriever.retrieve_async(
        query="Apple revenue 2024",
        expand_neighbors=False,
    )
    assert len(results) == 1
    assert results[0].ticker == "AAPL"


def test_search_branches_straddling_switch_never_mix_versions():
    old = _sample_chunk(uuid.uuid4())
    new = _sample_chunk(uuid.uuid4())
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.scalars.return_value = [old.document_id]
    with (
        patch("app.retrieval.retriever.search_keyword", return_value=[old]),
        patch("app.retrieval.retriever.search_semantic", return_value=[new]),
    ):
        results = Retriever(embedder=MockEmbedder(), engine=engine).retrieve(
            "Apple revenue", expand_neighbors=False
        )
    assert [r.chunk_id for r in results] == [new.id]


def _retrieve_fixture(monkeypatch, candidates, neighbors, query="Apple sales", top_n=5):
    monkeypatch.setattr(
        "app.retrieval.retriever.search_semantic", MagicMock(return_value=candidates)
    )
    monkeypatch.setattr(
        "app.retrieval.retriever.search_keyword", MagicMock(return_value=[])
    )
    monkeypatch.setattr("app.retrieval.retriever.fetch_neighbor_chunks", neighbors)
    return Retriever(embedder=MockEmbedder(), engine=MagicMock()).retrieve(
        query, top_n=top_n, expand_neighbors=True
    )


def test_first_last_and_overlapping_windows(monkeypatch):
    doc = uuid.uuid4()
    chunks = [_sample_chunk(doc, i) for i in (0, 2)]
    neighbors = MagicMock(return_value={1: "Shared middle row"})
    first, last = _retrieve_fixture(monkeypatch, chunks, neighbors)
    neighbors.assert_called_once()
    assert neighbors.call_args.kwargs["chunk_indices"] == [1, 3]
    for passage, chunk in zip((first, last), chunks, strict=True):
        assert passage.full_context_text.count("Shared middle row") == 1
        assert passage.text == chunk.chunk_text
        assert passage.chunk_id == chunk.id
    assert "Previous" not in first.full_context_text
    assert "Next" not in last.full_context_text


def test_comparison_retains_both_issuers_with_separate_windows(monkeypatch):
    apple, amazon = uuid.uuid4(), uuid.uuid4()
    chunks = [_sample_chunk(apple, i) for i in range(16)]
    other = _sample_chunk(amazon, 0)
    other.ticker, other.company_name = "AMZN", "Amazon"
    chunks.append(other)

    def lookup(*, conn, document_id, chunk_indices):
        assert chunk_indices == [1]
        return {1: "Apple Inc. row" if document_id == apple else "Amazon row"}

    hits = _retrieve_fixture(
        monkeypatch, chunks, lookup, "Compare Apple and Amazon sales", 2
    )
    assert [p.ticker for p in hits] == ["AAPL", "AMZN"]
    for hit in hits:
        assert hit.company_name + " row" in hit.full_context_text
        assert hit.full_context_text.count(" row") == 1


def test_large_neighbors_keep_complete_rows_nearest_owner(monkeypatch):
    chunk = _sample_chunk(uuid.uuid4(), 1)
    huge = "9" * 20000
    neighbors = MagicMock(return_value={0: huge + "\nprevious", 2: "next\n" + huge})
    (hit,) = _retrieve_fixture(monkeypatch, [chunk], neighbors)
    assert "previous" in hit.full_context_text and "next" in hit.full_context_text
    assert "999" not in hit.full_context_text
    assert chunk.chunk_text in hit.full_context_text


def test_single_chunk_has_no_synthetic_context(monkeypatch):
    chunk = _sample_chunk(uuid.uuid4(), 0)
    neighbors = MagicMock(return_value={})
    (hit,) = _retrieve_fixture(monkeypatch, [chunk], neighbors)
    assert neighbors.call_args.kwargs["chunk_indices"] == [1]
    assert hit.full_context_text == hit.text == chunk.chunk_text


def test_middle_chunk_requests_both_sides_once(monkeypatch):
    doc = uuid.uuid4()
    chunks = [_sample_chunk(doc, index) for index in (0, 1, 2)]
    neighbors = MagicMock(return_value={c.chunk_index: c.chunk_text for c in chunks})
    first, middle, last = _retrieve_fixture(monkeypatch, chunks, neighbors)
    neighbors.assert_called_once()
    assert neighbors.call_args.kwargs["chunk_indices"] == [0, 1, 2, 3]
    assert (
        first.text in middle.full_context_text and last.text in middle.full_context_text
    )
    assert last.text not in first.full_context_text
    assert first.text not in last.full_context_text


@pytest.mark.anyio
@pytest.mark.parametrize("with_table", [False, True])
async def test_default_search_skips_neighbors_without_changing_rank_or_units(monkeypatch, with_table):
    apple = _sample_chunk(uuid.uuid4(), is_table=with_table)
    amazon = _sample_chunk(uuid.uuid4())
    amazon.ticker, amazon.company_name = "AMZN", "Amazon"
    if with_table:
        apple.chunk_text = "Revenue, 2024 = 245,122."
    engine = MagicMock()
    conn = engine.connect.return_value.__enter__.return_value
    conn.execute.return_value = [(apple.document_id, (
        "| (In millions) | 2024 | 2023 |\n|---|---|---|\n| Revenue | 245,122 | 211,915 |"
    ))]
    neighbors = MagicMock(return_value={4: "Previous chunk"})
    monkeypatch.setattr("app.retrieval.retriever.fetch_neighbor_chunks", neighbors)
    monkeypatch.setattr("app.retrieval.retriever.search_keyword", MagicMock(return_value=[]))
    monkeypatch.setattr("app.retrieval.retriever.search_semantic", MagicMock(return_value=[apple, amazon]))
    retriever = Retriever(embedder=MockEmbedder(), engine=engine)
    query = "Compare Apple and Amazon revenue"
    default = await retriever.retrieve_async(query)
    neighbors.assert_not_called()
    assert engine.connect.call_count == 2 + int(with_table)
    assert conn.execute.call_count == int(with_table)
    assert all(hit.full_context_text == hit.text for hit in default)
    if with_table:
        hit = next(p for p in default if p.ticker == "AAPL")
        assert hit.table_units[("revenue", "2024", "245,122")] == "millions"
        assert conn.execute.call_args.args[1]["ids"] == [apple.document_id]
    expanded = retriever.retrieve(query, expand_neighbors=True)
    assert neighbors.call_count == 2
    assert all("Previous chunk" in p.full_context_text for p in expanded)
    assert [p.model_dump(exclude={"full_context_text"}) for p in default] == [
        p.model_dump(exclude={"full_context_text"}) for p in expanded
    ]


@patch("app.retrieval.retriever.search_keyword")
@patch("app.retrieval.retriever.search_semantic")
def test_matching_branches_keep_late_numeric_evidence(semantic, keyword):
    doc = uuid.uuid4()
    rows = [_sample_chunk(doc, i) for i in range(20)]
    rows[-1].chunk_text = "We repurchased 35 million shares for $410 million."
    semantic.return_value = keyword.return_value = rows
    hits = Retriever(embedder=MockEmbedder(), engine=MagicMock()).retrieve(
        "What did share repurchases total in 2024?", "AAPL", 2024
    )
    assert len(hits) == 5
    assert hits[0].chunk_id == rows[-1].id
    assert semantic.call_args.kwargs["limit"] == keyword.call_args.kwargs["limit"] == 20
