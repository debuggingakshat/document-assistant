from decimal import Decimal
from uuid import uuid4

import pytest

from app.grounding.financial import inventory
from app.retrieval.models import RetrievedPassage


def passage(text):
    return RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker="MSFT",
        company_name="Microsoft",
        fiscal_year=2025,
        filing_type="10-K",
        filing_date="",
        chunk_index=1,
        text=text,
        full_context_text=text,
        is_table=True,
        rrf_score=1,
    )


@pytest.mark.parametrize(
    "metric",
    [
        "Net sales",
        "Total assets",
        "Revenue",
        "Operating income (1)(2)",
        "Cash",
        "Cost of sales",
        "Capital expenditures",
        "Purchase commitments",
        "Research and development",
        "Inventories",
    ],
)
@pytest.mark.parametrize(
    "value,expected",
    [
        ("1,001", 1001),
        ("(500)", -500),
        ("0", 0),
        ("10.36%", Decimal("10.36")),
        ("$12", 12),
        ("£10", 10),
    ],
)
def test_exact_inventory(metric, value, expected):
    p = passage(
        f"| In millions | 2024 | 2025 |\n|---|---|---|\n| {metric} | {value} | 134 |"
    )
    a, b = inventory([p])
    assert (a.value, a.ticker, a.year, a.scale, a.source) == (
        expected,
        p.ticker,
        2024,
        "millions",
        p.chunk_id,
    )
    assert b.year == 2025 and b.value == 134 and metric in a.row and a.header in p.text


@pytest.mark.parametrize(
    "bad", ["2026", "2024", "Change estimate", "Projected", "FY", "2024/25", "1,24", ""]
)
def test_bad_dates(bad):
    assert not inventory(
        [
            passage(
                f"| Description | 2024 | {bad} |\n|---|---|---|\n| Revenue | 123 | 134 |"
            )
        ]
    )


@pytest.mark.parametrize("before", [0, 1, 10, 100, 200, 1000, 999, 2222, 5000, 9999])
@pytest.mark.parametrize("after", [0, 5, 10, 100, 500, 1000])
def test_change(before, after):
    from app.assistant.schemas import CitationItem, GroundedAnswer
    from app.grounding.financial import calculations
    from app.grounding.validator import GroundingValidator

    p = passage(
        f"| In millions | 2025 | 2024 |\n|---|---|---|\n| Total assets | {after} | {before} |"
    )
    (c,) = calculations([p])
    assert f"{after - before:+,} millions" in c.text and ("growth" in c.text) == bool(
        before
    )
    if before:
        assert f"{(after - before) / before * 100:.2f}%" in c.text
    item = CitationItem(
        chunk_id=p.chunk_id,
        ticker=p.ticker,
        fiscal_year=p.fiscal_year,
        snippet=p.text,
        citation_label="[^1]",
    )
    a = GroundedAnswer(answer=c.text + " [^1]", citations=[item])
    v = GroundingValidator()
    result = v.validate(a, [p], requires_evidence=True)
    assert result.is_valid, result.errors
    a.answer = a.answer.replace("assets", "sales")
    assert not v.validate(a, [p], requires_evidence=True).is_valid


@pytest.mark.parametrize("unit,amount", [("millions", "500"), ("billions", "0.5")])
def test_margin_normalization(unit, amount):
    from app.grounding.financial import calculations

    a = passage(
        "| In millions | 2025 |\n|---|---|\n| Operating Income | |\n| Division | (50) |"
    )
    b = passage(
        f"| In {unit} | 2025 |\n|---|---|\n| Net sales | |\n| Division | {amount} |"
    )
    assert calculations([a, b]) == []
    b.document_id = a.document_id
    (c,) = calculations([a, b])
    assert "-10.00%" in c.text and c.sources == (a.chunk_id, b.chunk_id)
    b.ticker = "AAPL"
    assert calculations([a, b]) == []


@pytest.mark.parametrize(
    "date", ["September 30,2024", "September 30, 2024", "Sep 30, 2024", "2024"]
)
@pytest.mark.parametrize("suffix", ["$ Change", "PercentageChange", "% Change"])
def test_column_variations(date, suffix):
    from app.grounding.financial import calculations

    p = passage(
        f"| (In millions, except percentages) | {date} | 2025 | {suffix} |\n|---|---|---|---|\n| Cash | 100 | 80 | (20) |"
    )
    (calc,) = calculations([p])
    assert "change -20 millions" in calc.text and "growth -20.00%" in calc.text
    assert not calculations([passage(p.text.replace(date, "Sep 31, 2024"))])


def test_footnotes_and_reconciliation():
    from app.grounding.financial import calculations

    p = passage("""| Description | 2024 | 2025 |
|---|---|---|
| iPhone (1) | $100 | $125 |
| Services (2) | 10 | 30 |
| Mac | 10 | 20 |
| iPad | 10 | 10 |
| Wearables, Home and Accessories (1)(2) | 30 | 15 |
| Total net sales | $160 | $200 |""")
    lines = [c.text for c in calculations([p])]
    assert any("iPhone share of net sales 62.50%" in l for l in lines)
    assert any("largest absolute net sales mix shift was Wearables" in l for l in lines)
    assert any("contribution to net sales increase 50.00%" in l for l in lines)
    assert not any(
        "share of" in c.text and "FY2025" in c.text
        for c in calculations([passage(p.text.replace("$200", "$201"))])
    )
