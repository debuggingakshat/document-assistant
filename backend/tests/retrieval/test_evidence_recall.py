"""Exercise real fusion and selection with fixed, offline search results."""

from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest

from app.retrieval import retriever
from app.retrieval.models import RetrievedChunk
from app.retrieval.reranker import FinancialCrossEncoderReranker
from app.retrieval.table_units import cell_scale
from scripts.run_eval_benchmark import BENCHMARK_QUERIES, first_rank

AMAZON = BENCHMARK_QUERIES[5]
GROSS = "Purchases of property and equipment"
NET = GROSS + ", net of proceeds from sales and incentives"
CASH_FLOW = f"""(in millions)

| Description | 2023 | 2024 |
|---|---|---|
| {GROSS} | (52,729) | (82,999) |"""


def chunk(case, index, text):
    return RetrievedChunk(
        id=UUID(int=index),
        document_id=UUID(int=100),
        chunk_index=index,
        chunk_text=text,
        token_count=30,
        ticker=case.ticker,
        company_name=case.ticker,
        fiscal_year=case.fiscal_year,
        filing_type="10-K",
        filing_date="2025-02-07",
        metadata={"accession_number": case.accession, "is_table": True},
    )


def pipeline(monkeypatch, dense, sparse, adjacent):
    monkeypatch.setattr(retriever, "search_semantic", Mock(return_value=dense))
    monkeypatch.setattr(retriever, "search_keyword", Mock(return_value=sparse))
    neighbors = Mock(return_value=adjacent)
    monkeypatch.setattr(retriever, "fetch_neighbor_chunks", neighbors)
    engine = MagicMock()
    engine.connect.return_value.__enter__.return_value.execute.return_value = [
        (UUID(int=100), CASH_FLOW)
    ]
    return retriever.Retriever(engine=engine, embedder=Mock()), neighbors


@pytest.mark.parametrize("case", BENCHMARK_QUERIES, ids=lambda case: str(case.id))
def test_neighbor_context_cannot_change_owner_recall(monkeypatch, case):
    evidence = "\n".join(case.target_terms)
    rows = [chunk(case, i, "Other text") for i in range(1, 7)]
    rows[2].chunk_text = evidence
    search, neighbors = pipeline(monkeypatch, rows, rows, {3: evidence})
    args = (case.query, case.ticker, case.fiscal_year)
    plain = search.retrieve(*args)
    neighbors.assert_not_called()
    expanded = search.retrieve(*args, expand_neighbors=True)
    neighbors.assert_called_once()
    assert first_rank(case, plain) == first_rank(case, expanded) is not None
    adjacent = next(hit for hit in expanded if hit.chunk_index == 2)
    assert evidence in adjacent.full_context_text
    assert not case.matches(adjacent)
    for a, b in zip(plain, expanded, strict=True):
        assert a == b.model_copy(update={"full_context_text": b.text})


def test_neighbor_only_evidence_is_not_a_hit(monkeypatch):
    rows = [chunk(AMAZON, 1, "Management commentary")]
    search, _ = pipeline(monkeypatch, rows, rows, {2: AMAZON.target_terms[0]})
    for expand in (False, True):
        hits = search.retrieve(AMAZON.query, "AMZN", 2024, expand_neighbors=expand)
        assert first_rank(AMAZON, hits) is None


@pytest.mark.parametrize("count", [5, 16])
@pytest.mark.parametrize("fusion_only", [False, True])
def test_exact_purchases_survive_overlapping_net_results(monkeypatch, count, fusion_only):
    # Raw keyword rank four is recorded. Dense ranks and overlap are simulated.
    rows = [chunk(AMAZON, i, f"{NET}, 2024 = (77,658).") for i in range(1, 4)]
    rows.extend(
        chunk(AMAZON, i, "Equipment sales, 2024 = 5,341.") for i in range(4, count + 1)
    )
    owner = chunk(AMAZON, 30, f"{GROSS}, 2023 = (52,729). {GROSS}, 2024 = (82,999).")
    sparse = [*rows[:3], owner, *rows[3:]]
    search, _ = pipeline(monkeypatch, rows, sparse, {})
    # Isolate the last-slot fallback from the default financial row promotion.
    if fusion_only:
        search.reranker = FinancialCrossEncoderReranker(cross_weight=0)
    expected = [*rows[:4], owner] if fusion_only else [owner, *rows[:4]]
    assert first_rank(AMAZON, sparse) == 4
    for expand in (False, True):
        hits = search.retrieve(AMAZON.query, "AMZN", 2024, expand_neighbors=expand)
        assert [hit.chunk_id for hit in hits] == [r.id for r in expected]
        assert first_rank(AMAZON, hits) == (5 if fusion_only else 1)
        assert cell_scale(AMAZON.target_terms[0], hits[4 if fusion_only else 0].table_units) == "millions"


@pytest.mark.parametrize(
    ("query", "text"),
    [
        (AMAZON.query, f"{NET}, 2024 = (77,658)."),
        (AMAZON.query, f"{GROSS}, 2023 = (52,729)."),
        (AMAZON.query, f"{GROSS}, 2024 = ."),
        (f"Amazon {NET} 2024", AMAZON.target_terms[0]),
        ("Amazon property and equipment 2024", AMAZON.target_terms[0]),
    ],
)
def test_partial_or_qualified_row_cannot_displace_a_hit(monkeypatch, query, text):
    rows = [chunk(AMAZON, i, "Other costs, 2024 = 5,341.") for i in range(1, 6)]
    search, _ = pipeline(monkeypatch, rows, [chunk(AMAZON, 30, text), *rows], {})
    hits = search.retrieve(query, "AMZN", 2024)
    assert [hit.chunk_id for hit in hits] == [row.id for row in rows]


def test_specific_line_item_reserves_only_one_slot_for_another_issuer(monkeypatch):
    case = BENCHMARK_QUERIES[0]
    rows = [chunk(case, i, "Other costs, 2024 = 1,234.") for i in range(1, 6)]
    label = "Payments for manufacturing equipment"
    owner = chunk(case, 10, f"{label}, 2024 = $5,678.")
    search, _ = pipeline(monkeypatch, rows, [owner, *rows], {})
    query = f"Apple {label.lower()} 2024"
    # The query itself supplies the period for scoring, even without filters.
    for ticker, year in [(case.ticker, 2024), (None, 2024), (case.ticker, None)]:
        hits = search.retrieve(query, ticker, year)
        assert [hit.chunk_id for hit in hits] == [row.id for row in [owner, *rows[:4]]]
    assert search.retrieve(query, case.ticker, 2024, top_n=1)[0].chunk_id == owner.id

    # Only the fallback depends on both filters and more than one result.
    search.reranker = FinancialCrossEncoderReranker(cross_weight=0)
    hits = search.retrieve(query, case.ticker, 2024)
    assert [hit.chunk_id for hit in hits] == [row.id for row in [*rows[:4], owner]]
    for ticker, year in [(None, 2024), (case.ticker, None)]:
        hits = search.retrieve(query, ticker, year)
        assert [hit.chunk_id for hit in hits] == [row.id for row in rows]
    assert search.retrieve(query, case.ticker, 2024, top_n=1)[0].chunk_id == rows[0].id
