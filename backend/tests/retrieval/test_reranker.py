"""Unit tests for the two-stage financial cross-encoder reranker."""

import uuid

from app.retrieval.models import FusedChunk, RetrievedChunk
from app.retrieval.reranker import FinancialCrossEncoderReranker


def _make_fused_chunk(
    text: str,
    fiscal_year: int = 2024,
    is_table: bool = False,
    headings: list[str] | None = None,
    rrf_score: float = 0.03,
) -> FusedChunk:
    chunk = RetrievedChunk(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        chunk_index=1,
        chunk_text=text,
        token_count=20,
        metadata={"is_table": is_table, "headings": headings or []},
        ticker="AAPL",
        company_name="Apple Inc.",
        fiscal_year=fiscal_year,
        filing_type="10-K",
        filing_date="2024-11-01",
        score=0.8,
        search_type="hybrid",
    )
    return FusedChunk(chunk=chunk, rrf_score=rrf_score)


def test_cross_encoder_prioritizes_exact_table_and_year() -> None:
    reranker = FinancialCrossEncoderReranker()

    # Candidate A: Narrative commentary mentioning 2023
    cand_a = _make_fused_chunk(
        text="The company considers macroeconomic factors during 2023.",
        fiscal_year=2023,
        is_table=False,
        rrf_score=0.032,
    )

    # Candidate B: Financial table with formatted rows for 2024
    cand_b = _make_fused_chunk(
        text="iPhone net sales: 2024 = $201,183 million; 2023 = $200,583 million.",
        fiscal_year=2024,
        is_table=True,
        headings=["Item 7. MD&A", "Results of Operations"],
        rrf_score=0.030,
    )

    query = "What were Apple's iPhone net sales in 2024?"
    reranked = reranker.rerank(query, [cand_a, cand_b], top_n=2)

    # Candidate B should leapfrog Candidate A because of exact year, table structure, and financial figures
    assert len(reranked) == 2
    assert reranked[0].chunk.id == cand_b.chunk.id
    assert reranked[0].chunk.fiscal_year == 2024


def test_fiscal_aliases_and_ranges():
    reranker = FinancialCrossEncoderReranker()
    earlier = _make_fused_chunk("Revenue", fiscal_year=2023)
    later = _make_fused_chunk("Revenue", fiscal_year=2024)
    for query in ("FY24", "FY2024", "latest 10-K"):
        expected = (
            later
            if query != "latest 10-K"
            else _make_fused_chunk("Revenue", fiscal_year=2025)
        )
        assert reranker.rerank(query, [earlier, expected])[0].chunk == expected.chunk
    assert reranker.score_cross_features("2023 to 2024", earlier) == 0
    assert reranker.score_cross_features("2023 to 2024", later) == 0


def test_requested_row_can_recover_from_one_branch_without_substring_matches():
    other = _make_fused_chunk("Operating expenses, 2024 = $95,000.", is_table=True)
    owner = _make_fused_chunk(
        "Advertising services, 2024 = $42,000.", is_table=True, rrf_score=0.016
    )
    question = "Advertising services revenue in 2024"
    ranked = FinancialCrossEncoderReranker().rerank(question, [other, owner])
    assert ranked[0].chunk.id == owner.chunk.id
    for text in (
        "Advertising services fees, 2024 = $42,000.",
        "Advertising services, 2024 = .",
        "Advertising services, 2023 = $42,000.",
    ):
        near = _make_fused_chunk(text, is_table=True, rrf_score=0.016)
        assert (
            FinancialCrossEncoderReranker().rerank(question, [other, near])[0].chunk
            == other.chunk
        )
    pure = FinancialCrossEncoderReranker(cross_weight=0)
    assert pure.rerank(question, [other, owner])[0].chunk == other.chunk


def test_cloud_comparison_requires_growth_for_the_named_business() -> None:
    unrelated = _make_fused_chunk("Acme Cloud expanded. Windows revenue increased 25%.")
    relevant = _make_fused_chunk("Acme Cloud revenue increased 10%.")
    query = "Compare revenue growth for Acme Cloud and Delta Cloud"
    assert (
        FinancialCrossEncoderReranker().rerank(query, [unrelated, relevant])[0].chunk
        == relevant.chunk
    )


def test_growth_rate_prefers_requested_row_with_both_periods() -> None:
    partial = _make_fused_chunk(
        "| 2022 | 2023 | Delivery | $123 | $345 |", is_table=True
    )
    full = _make_fused_chunk("| 2023 | 2024 | Delivery | $345 | $456 |", is_table=True)
    query = "What was the delivery growth rate from 2023 to 2024?"
    assert (
        FinancialCrossEncoderReranker().rerank(query, [partial, full])[0].chunk
        == full.chunk
    )


def test_segment_growth_prefers_requested_measure_over_margin():
    margin = _make_fused_chunk("Mobile gross margin increased to 42%.", rrf_score=0.032)
    other = _make_fused_chunk("Hardware revenue increased 18% to $17 billion.")
    sales = _make_fused_chunk(
        "Mobile revenue grew 12% to $14 billion.", rrf_score=0.024
    )
    hits = FinancialCrossEncoderReranker().rerank(
        "Report mobile revenue totals and its percentage growth", [margin, other, sales]
    )
    assert hits[0].chunk == sales.chunk


def test_sales_contribution_prefers_amount_over_product_description():
    overview = _make_fused_chunk(
        "Wearables are a fast growing product.", rrf_score=0.032
    )
    amount = _make_fused_chunk(
        "Wearables revenue for fiscal 2024 was $6 billion.", rrf_score=0.023
    )
    hits = FinancialCrossEncoderReranker().rerank(
        "How much did Wearables contribute to total sales in 2024?", [overview, amount]
    )
    assert hits[0].chunk == amount.chunk


def test_contribution_accepts_segment_table_without_adjacent_revenue_word():
    table = _make_fused_chunk(
        "| Revenue | 2024 | 2023 | Medical devices | 2,300 | 1,200 |",
        is_table=True,
        rrf_score=0.015,
    )
    overview = _make_fused_chunk("Medical devices include surgical instruments.")
    hits = FinancialCrossEncoderReranker().rerank(
        "What did medical devices contribute to annual sales?", [overview, table]
    )
    assert hits[0].chunk == table.chunk


def test_department_headcount_beats_payroll_and_company_total():
    total = _make_fused_chunk(
        "We had 12,800 employees. Research and development expenses were $300 million."
    )
    expense = _make_fused_chunk("We invested $ 4,200 in research and development.")
    for wording in (
        "720 employees worked in research and development.",
        "2,410 were engaged in research and development.",
    ):
        team = _make_fused_chunk(wording, rrf_score=0.017)
        hits = FinancialCrossEncoderReranker().rerank(
            "How many employees were in R&D?", [total, expense, team]
        )
        assert hits[0].chunk == team.chunk
