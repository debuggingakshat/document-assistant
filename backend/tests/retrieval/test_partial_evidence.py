"""Independent evidence checks for the frozen partial drafts, without model calls."""

import re
from datetime import date
from decimal import Decimal
from itertools import pairwise
from time import strptime

import pytest

from tests.retrieval import test_starter_ranking as ranking

corpus = ranking.corpus


def _sources(monkeypatch, corpus, number):
    question = ranking._CASES[number - 1]["question"]
    hits, _ = ranking._retrieve(monkeypatch, corpus, question)
    return [p.text for p in hits if p.fiscal_year == 2024]


def _amounts(sources, label, section=""):
    for table in sources:
        if not table.startswith("| Description |") or section not in table:
            continue
        years = re.findall(r"20\d\d", table.split("| |---")[0])
        body = table.split(section, 1)[1] if section else table
        row = body.split("**")[0].partition(f"| {label} | ")[2]
        if row:
            values = row.split(" |")[: len(years)]
            return dict(
                zip(
                    years,
                    (Decimal(v.strip().lstrip("$").replace(",", "")) for v in values),
                    strict=True,
                )
            )
    pytest.fail(f"Missing {section} {label}")


def _percent(amount, base):
    return (100 * amount / base).quantize(Decimal("0.01"))


def test_aws_margins_use_same_segment_and_period(monkeypatch, corpus):
    sources = _sources(monkeypatch, corpus, 10)
    sales = _amounts(sources, "Net sales", "**AWS**")
    income = _amounts(sources, "Operating income", "**AWS**")
    for year, expected in [("2023", "27.14"), ("2024", "37.04")]:
        assert _percent(income[year], sales[year]) == Decimal(expected)


def test_services_margin_uses_segment_total(monkeypatch, corpus):
    sources = _sources(monkeypatch, corpus, 30)
    income = _amounts(sources, "Google Services", "**Operating income (loss):**")
    revenue = _amounts(sources, "Google Services total")
    assert _percent(income["2024"], revenue["2024"]) == Decimal("39.77")


def test_cost_growth_keeps_the_two_bases_separate(monkeypatch, corpus):
    sources = _sources(monkeypatch, corpus, 28)
    costs = _amounts(sources, "Fulfillment", "**Operating Expenses:**")
    assert _percent(costs["2024"] - costs["2023"], costs["2023"]) == Decimal("8.70")
    shipping = re.search(
        r"Shipping costs were \$([\d.]+) billion and \$([\d.]+) billion in 2023 and 2024",
        " ".join(sources),
    )
    assert shipping
    earlier, later = map(Decimal, shipping.groups())
    assert _percent(later - earlier, earlier) == Decimal("7.04")


def test_declaration_and_payment_dates_cross_fiscal_boundary(monkeypatch, corpus):
    sources = _sources(monkeypatch, corpus, 33)
    table = next(s for s in sources if s.startswith("| Declaration Date |"))
    assert any(s.startswith("| Year Ended June 30, | 2024") for s in sources)
    totals = []
    for column in (0, 2):
        amounts = []
        for row in re.split(r"\| \| (?=[A-Z][a-z]+ \d+, 20\d\d)", table):
            cells = [c.strip() for c in row.split("|")]
            if not re.fullmatch(r"[A-Z][a-z]+ \d+, 20\d\d", cells[0]):
                continue
            event = date(*strptime(cells[column], "%B %d, %Y")[:3])
            if date(2023, 7, 1) <= event < date(2024, 7, 1):
                amounts.append(Decimal(cells[3].lstrip("$")))
        assert len(amounts) == 4
        totals.append(sum(amounts))
    assert totals == [Decimal("3.00"), Decimal("2.93")]


def test_cloud_sales_exist_in_filings(monkeypatch, corpus):
    sources = _sources(monkeypatch, corpus, 19)
    for ticker, row, query in [
        (
            "AMZN",
            "| AWS | 90,757 | 107,556 |",
            "What were AWS net sales in 2024 for Amazon?",
        ),
        (
            "GOOGL",
            "| Google Cloud | 33,088 | 43,229 |",
            "What were Google Cloud revenues in 2024 for Alphabet?",
        ),
    ]:
        if not any(row in s for s in sources):
            focused, _ = ranking._retrieve(monkeypatch, corpus, query)
            assert any(
                p.ticker == ticker and p.fiscal_year == 2024 and row in p.text
                for p in focused
            )


def test_customer_threshold_has_adjacent_definition(monkeypatch, corpus):
    hits, _ = ranking._retrieve(monkeypatch, corpus, ranking._CASES[12]["question"])
    table = next(p.text for p in hits if "Direct Customer A12 %*" in p.text)
    assert "Direct Customer B11 %13 %" in table
    note = "Less than 10% of total revenue"
    rows = [r for r, *_ in corpus[0]]
    assert any(
        r.chunk_text == table
        and r.document_id == following.document_id
        and note in following.chunk_text
        for r, following in pairwise(rows)
    )


def test_reported_growth_can_be_cross_checked_against_sales(monkeypatch, corpus):
    hits, _ = ranking._retrieve(monkeypatch, corpus, ranking._TRANSFER[5][2])
    table = next(
        p.text for p in hits if "**Year-over-year Percentage Growth:**" in p.text
    )
    sales = _amounts([table], "AWS", "**Net Sales:**")
    growth = _amounts([table], "AWS", "**Year-over-year Percentage Growth:**")
    rate = _percent(sales["2021"] - sales["2020"], sales["2020"])
    assert round(rate) == growth["2021"] == 37
