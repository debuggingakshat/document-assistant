from unittest.mock import MagicMock

from app.retrieval.expansion import expand_financial_query
from app.retrieval.queries import (
    extract_salient_keywords,
    search_keyword,
    search_semantic,
)


def test_distinct_metrics_and_multiple_expansions():
    dense, lexical = expand_financial_query("EBITDA capex and RPO")
    for query in (dense, lexical):
        assert "operating income" not in query
        assert "EBITDA" in query
        assert "property and equipment" in query
        assert "remaining performance obligations" in query
    assert expand_financial_query('"advertising revenue"')[1] == '"advertising revenue"'


def test_keywords():
    assert extract_salient_keywords(
        'Please show "cost of sales" 10-K 12.5% $1,234 7 7'
    ) == ['"cost of sales"', "10-k", "12.5", "1,234", "7"]
    conn = MagicMock()
    search_keyword(conn, "please show the filings")
    conn.execute.assert_not_called()


def test_filtered_search_sql():
    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.fetchall.return_value = []
    search_semantic(conn, [1, 0], "aapl", 2024)
    search_keyword(conn, 'sales "operating income" 2024', "aapl", 2024)
    dense, strict, relaxed = conn.execute.call_args_list
    assert "dc.embedding IS NOT NULL" in str(dense.args[0])
    assert strict.args[1]["query_text"] == 'sales "operating income" 2024'
    assert relaxed.args[1]["query_text"] == 'sales OR "operating income"'
    for call in (dense, strict, relaxed):
        sql = str(call.args[0])
        assert "sd.ticker = :ticker" in sql and "sd.fiscal_year = :fiscal_year" in sql
        assert "dc.id ASC" in sql
        assert call.args[1]["ticker"] == "AAPL" and call.args[1]["fiscal_year"] == 2024


def test_strict_rows_do_not_consume_fallback_slots():
    from uuid import UUID

    def row(index):
        return {
            "id": UUID(int=index),
            "document_id": UUID(int=10),
            "chunk_index": index,
            "chunk_text": "EBITDA disclosure",
            "token_count": 2,
            "metadata": {},
            "ticker": "AAPL",
            "company_name": "Apple",
            "fiscal_year": 2024,
            "filing_type": "10-K",
            "filing_date": "2024-11-01",
            "source_url": None,
            "rank": 1,
        }

    conn = MagicMock()
    conn.execute.return_value.mappings.return_value.fetchall.side_effect = [
        [row(1)],
        [row(2), row(1), row(3)],
    ]
    hits = search_keyword(conn, "EBITDA disclosure", limit=3)
    assert [hit.chunk_index for hit in hits] == [1, 2, 3]
    assert conn.execute.call_args.args[1]["limit"] == 3
