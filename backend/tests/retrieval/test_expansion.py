"""Unit tests for financial query expansion."""

from app.retrieval.expansion import expand_financial_query, filing_keywords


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


def test_spending_keywords_target_filing_tables() -> None:
    keywords = filing_keywords("Compare capital expenditures", "fallback")
    assert '"net cash used in investing activities"' in keywords
    assert '"additions to property and equipment"' in keywords
    assert '"operating expenses"' in filing_keywords("Fulfillment costs", "fallback")
    assert filing_keywords("Fulfillment center locations", "original") == "original"
    assert filing_keywords('"fulfillment costs"', "literal") == "literal"


def test_sales_contribution_seeks_revenue_without_changing_literal_search():
    query = "What did medical devices contribute to consolidated sales?"
    assert '"medical devices revenue"' in filing_keywords(query, query)
    assert (
        filing_keywords('What did "medical devices" contribute to sales?', "literal")
        == "literal"
    )
    assert (
        filing_keywords("What did inflation contribute to costs?", "original")
        == "original"
    )


def test_department_staff_search_pairs_function_with_people_terms():
    for query in (
        "How many people work in R&D?",
        "Research and development headcount",
        "R & D staff size",
    ):
        dense, expanded = expand_financial_query(query)
        assert query in dense
        assert "research and development" in dense.lower()
        keywords = filing_keywords(query, expanded)
        assert 'employees "research and development"' in keywords
        assert 'personnel "research and development"' in keywords


def test_department_staff_search_respects_other_intents():
    for query in (
        "R&D expenses",
        "What did we spend on R&D per employee?",
        '"R&D" staff',
        "R&D OR staff",
    ):
        dense, expanded = expand_financial_query(query)
        assert dense == filing_keywords(query, expanded) == query
