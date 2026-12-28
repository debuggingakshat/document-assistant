"""Financial table scoring with synthetic filings."""

from uuid import UUID

import pytest

from app.retrieval.financial_rows import eligible_row
from app.retrieval.joint_measures import joint_measures
from app.retrieval.models import FusedChunk, RetrievedChunk
from app.retrieval.reranker import (
    FinancialCrossEncoderReranker,
    _base_evidence_bonus,
    _evidence_bonus,
)


def table(text: str) -> RetrievedChunk:
    return RetrievedChunk(
        id=UUID(int=1),
        document_id=UUID(int=2),
        chunk_index=1,
        chunk_text=text,
        token_count=24,
        metadata={"is_table": True},
        ticker="EX",
        company_name="Example",
        fiscal_year=2023,
        filing_type="10-K",
        filing_date="2023-12-31",
    )


@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        ("Orbit net sales", "Net sales by product:\nOrbit (1), 2023 = $987.", True),
        ("Orbit net sales", "Long-lived assets:\nOrbit, 2023 = 987.", False),
        (
            "Orbit operating profit",
            "Operating income (loss), 2023 = . Orbit, 2023 = (9).",
            True,
        ),
        (
            "Orbit operating profit",
            "Operating income, 2023 = . Assets, 2023 = . Orbit, 2023 = 9.",
            False,
        ),
        (
            "Orbit operating income and sales",
            "Net sales, 2023 = . Orbit, 2023 = 9.",
            False,
        ),
        ("Total liability balance", "Total liabilities, Sep 30,2023 = 1,654.", True),
        ("Repayments of debt", "Repayments of debt, 2023 = (50).", True),
        ("Gross margin percentage", "Gross margin, 2023 = 67%.", True),
        ("Gross margin percentage", "Gross margin, 2023 = $67.", False),
        ("Gross margin in dollars", "Gross margin, 2023 = 67%.", False),
        ("Training costs", "Training costs, 2022 = 8.", False),
        ("Training costs", "Training costs, 2023 = 8. Training costs,  = 9.", False),
        (
            "Training costs",
            "Stock-based compensation:\n(In millions)\nTraining costs, 2023 = 8.",
            False,
        ),
        ("Training costs increase", "Training costs, 2023 = 8.", False),
        ("Travel costs excluding training costs", "Training costs, 2023 = 8.", False),
        ("Apple and Amazon training costs", "Training costs, 2023 = 8.", False),
    ],
)
def test_row_eligibility(query: str, text: str, expected: bool) -> None:
    assert eligible_row(f"FY2023 {query}", table(text)) is expected


QUERY = "FY2023 research costs and delivery costs"
FIRST = "Research costs, 2023 = 42."
SECOND = "Delivery costs, 2023 = 23."
PAIR = f"{FIRST} {SECOND}"


@pytest.mark.parametrize(
    "text",
    [
        FIRST,
        f"{FIRST} {FIRST}",
        f"{FIRST} Delivery costs, 2022 = 23.",
        f"{FIRST} Delivery costs, 2023 = 23%.",
        f"{FIRST}\nNew schedule:\n{SECOND}",
        f"Stock-based compensation expense:\n{PAIR}",
        f"Long-lived assets:\n{PAIR}",
    ],
)
def test_reject_incomplete_or_unrequested_pair(text: str) -> None:
    assert not joint_measures(QUERY, table(text))


@pytest.mark.parametrize(
    "marker", ["without", "except", "separate from", "rather than", "instead of"]
)
def test_exclusions(marker: str) -> None:
    assert not joint_measures(
        f"FY2023 research costs {marker} delivery costs and taxes", table(PAIR)
    )
    assert joint_measures(f"{QUERY} {marker} taxes", table(PAIR))


def test_caption_scope_is_local() -> None:
    narrow = f"Stock-based compensation:\n{PAIR}"
    assert joint_measures(QUERY + " for stock-based compensation", table(narrow))
    assert joint_measures(QUERY, table(f"{narrow}\nOperating expenses:\n{PAIR}"))


def test_measures_share_a_segment_across_headings() -> None:
    query = "West sales and operating income FY2023"
    sales = "Sales, 2023 = . West, 2023 = 54."
    profit = "Operating profit, 2023 = . West, 2023 = (9)."
    assert joint_measures(query, table(f"{sales} {profit}"))
    assert not joint_measures(query, table(f"{sales} {profit.replace('West', 'East')}"))


def test_row_floor_and_joint_bonus_in_reranking() -> None:
    one = table(FIRST)
    both = table(PAIR).model_copy(update={"id": UUID(int=3)})
    assert _base_evidence_bonus(QUERY, one) == _base_evidence_bonus(QUERY, both)
    assert _evidence_bonus(QUERY, one) == 0.50
    assert _evidence_bonus(QUERY, both) == pytest.approx(0.62)
    candidates = [
        FusedChunk(chunk=one, rrf_score=0.03),
        FusedChunk(chunk=both, rrf_score=0.028),
    ]
    assert FinancialCrossEncoderReranker().rerank(QUERY, candidates)[0].chunk == both
    assert (
        FinancialCrossEncoderReranker(cross_weight=0).rerank(QUERY, candidates)[0].chunk
        == one
    )


def test_row_floor_requires_table_metadata() -> None:
    prose = table(FIRST).model_copy(update={"metadata": {}})
    assert _evidence_bonus(QUERY, prose) == _base_evidence_bonus(QUERY, prose) < 0.50


def test_joint_bonus_is_independent_of_table_flag() -> None:
    chunk = table(PAIR).model_copy(update={"metadata": {}})
    assert _evidence_bonus(QUERY, chunk) == pytest.approx(
        _base_evidence_bonus(QUERY, chunk) + 0.12
    )


def test_repeated_operating_cell_uses_first_heading() -> None:
    row = "Harbor, 2023 = 36."
    chunk = table(f"Assets, 2023 = . {row} Operating income, 2023 = . {row}")
    assert not eligible_row("Harbor operating income FY2023", chunk)


def test_dividends_and_repurchases_in_dated_columns() -> None:
    query = "FY2023 cash dividends and stock buybacks"
    text = "Payments for dividends, May 1,2023 = (50). Common stock repurchases, May 1,2023 = (39)."
    assert joint_measures(query, table(text))
    assert not joint_measures(query, table(text.replace("2023 = (39)", "2022 = (39)")))
