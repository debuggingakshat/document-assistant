"""Offline comparison coverage at the SQL, ranking and chat boundaries."""

import asyncio
from itertools import product
from unittest.mock import MagicMock, Mock

import pytest

from app.chat.orchestrator import plan_retrieval
from app.retrieval.comparison import comparison_scope
from app.retrieval.queries import search_keyword, search_semantic
from app.retrieval.reranker import _evidence_bonus
from scripts.smoke_test_client_brief import QUESTIONS
from tests.retrieval import test_starter_ranking as ranking

corpus = ranking.corpus


def test_explicit_filters_and_bounded_ranges():
    question = "Compare Apple and Microsoft from 2021 through 2025"
    assert comparison_scope(question, "AAPL", 2024) is None
    scope = comparison_scope(question, None, None)
    assert scope.passage_limit == 10
    assert scope.years == (2021, 2025, 2022, 2023, 2024)
    assert comparison_scope("Apple 2021 vs 2025", "AAPL", None).years == (2021, 2025)
    assert comparison_scope("Apple in 2024", "AAPL", 2024) is None
    assert comparison_scope(
        "All five companies from 2021 to 2025", None, None
    ).years == (2021, 2025)


def test_branches_balance_before_limit_and_keep_filters():
    scope = comparison_scope("Apple vs Amazon FY22 and FY24", None, None)
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.fetchall.return_value = []
    search_semantic(conn, [0.1], comparison=scope)
    search_keyword(conn, "operating income", comparison=scope)
    for i, call in enumerate(conn.execute.call_args_list):
        sql, params = call.args
        assert "PARTITION BY ticker, fiscal_year ORDER BY " + (
            "rank DESC" if i else "distance ASC"
        ) in str(sql)
        assert "retired_index" in str(sql)
        assert str(sql).count("LIMIT") == 1
        assert params["issuers"] == ["AAPL", "AMZN"]
        assert params["years"] == [2022, 2024]
    assert conn.execute.call_count == 3  # Includes the relaxed keyword retry.


def test_geographic_amounts_beat_currency_prose():
    question = "What are the geographic revenue exposures?"
    table = Mock(
        chunk_text="United States | $12,345 | Europe | $21,345", fiscal_year=2025
    )
    prose = Mock(
        chunk_text="Currency exposures in Europe and Japan affected revenue of $12,345.",
        fiscal_year=2025,
    )
    assert _evidence_bonus(question, table) > _evidence_bonus(question, prose)


@pytest.mark.parametrize("number", range(1, 10))
def test_client_filing_coverage(monkeypatch, corpus, number):
    svc, branches = ranking.offline_retriever(monkeypatch, corpus)
    hits = asyncio.run(plan_retrieval(QUESTIONS[number - 1].query, []).retrieve(svc))
    svc.embedder.embed_text.assert_called_once()
    assert all(len(rows) <= 20 for rows in branches.values())
    pairs = {(hit.ticker, hit.fiscal_year) for hit in hits}
    companies = {"AAPL", "AMZN", "GOOGL", "NVDA", "MSFT"}
    if number <= 5:
        assert pairs == set(
            product([QUESTIONS[number - 1].expected_ticker], range(2021, 2026))
        )
    elif number == 6:
        assert pairs == set(product(companies, [2021, 2025]))
    elif number == 7:
        for ticker in ("AAPL", "NVDA"):
            assert len({y for t, y in pairs if t == ticker}) >= 2
    elif number == 8:
        assert {t for t, _ in pairs} == companies - {"AAPL"}
    else:
        assert pairs == set(product(companies, [2025]))


def test_unseen_pair_respects_small_caller_limit(monkeypatch, corpus):
    svc, _ = ranking.offline_retriever(monkeypatch, corpus)
    query = "Contrast Amazon and Alphabet operating expenses in FY2022 and FY2024"
    hits = svc.retrieve(query, top_n=4)
    assert {(h.ticker, h.fiscal_year) for h in hits} == set(
        product(["AMZN", "GOOGL"], [2022, 2024])
    )
    capped = svc.retrieve(query, top_n=2)
    assert len(capped) == 2
    assert {h.ticker for h in capped} == {"AMZN", "GOOGL"}


def test_risk_comparisons_prefer_downside_language():
    question = "Compare supply chain risk factors across the five companies."
    exposure = Mock(
        chunk_text="Supply chain delays could adversely affect shipments.",
        fiscal_year=2025,
    )
    overview = Mock(
        chunk_text="Our supply chain includes global suppliers.", fiscal_year=2025
    )
    assert _evidence_bonus(question, exposure) > _evidence_bonus(question, overview)
