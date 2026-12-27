"""Unit tests for financial query expansion."""

from app.retrieval.expansion import expand_financial_query


def test_expand_financial_query_capex() -> None:
    query = "Amazon capex 2024"
    expanded_semantic, fts_query = expand_financial_query(query)
    assert "property and equipment" in expanded_semantic
    assert '"property and equipment"' in fts_query


def test_expand_financial_query_buyback() -> None:
    query = "Apple buybacks in fiscal 2024"
    expanded_semantic, fts_query = expand_financial_query(query)
    assert "repurchases of common stock" in expanded_semantic
    assert '"repurchases of common stock"' in fts_query


def test_expand_financial_query_no_match() -> None:
    query = "Who is the CEO of Apple?"
    expanded_semantic, fts_query = expand_financial_query(query)
    assert expanded_semantic == query
    assert fts_query == query


def test_filing_labels_keep_quoted_and_qualified_requests():
    from app.retrieval.expansion import filing_keywords

    for question in (
        'Compare "capital expenditures" and headcount',
        "Purchases of property and equipment net of proceeds, capital expenditures",
        "Google Services operating income and operating margin in 2024",
        "Headcount OR advertising services",
        "Apple revenue growth trajectory",
    ):
        _, expanded = expand_financial_query(question)
        assert filing_keywords(question, expanded) == expanded


def test_market_labels_only_narrow_the_keyword_branch():
    from app.retrieval.expansion import filing_keywords

    question = "Compare compute revenue and networking revenue in 2025"
    dense, expanded = expand_financial_query(question)
    assert dense == question
    labels = filing_keywords(question, expanded)
    assert '"compute"' in labels and '"networking"' in labels
    assert labels.count('"revenue by end market"') == 1
