"""Unit tests for GroundingValidator."""

import uuid

import pytest

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


def _make_passage(
    chunk_id: uuid.UUID | None = None,
    ticker: str = "AAPL",
    fiscal_year: int = 2024,
    text: str = "iPhone sales reached $201 billion in fiscal 2024.",
) -> RetrievedPassage:
    cid = chunk_id or uuid.uuid4()
    return RetrievedPassage(
        chunk_id=cid,
        document_id=uuid.uuid4(),
        ticker=ticker,
        company_name=f"{ticker} Corp",
        fiscal_year=fiscal_year,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=1,
        text=text,
        full_context_text=text,
        rrf_score=0.03,
        headings=["Item 7. MD&A"],
        citation_source=f"{ticker} FY{fiscal_year} 10-K [Item 7. MD&A]",
    )


def test_valid_grounded_answer() -> None:
    """Properly grounded citations should validate successfully."""
    p1 = _make_passage(text="iPhone net sales were $201,183 million in 2024.")
    p2 = _make_passage(text="Services net sales reached $96,169 million.")

    answer = GroundedAnswer(
        answer="iPhone generated $201,183 million [^1] and Services generated $96,169 million [^2].",
        citations=[
            CitationItem(
                chunk_id=p1.chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
                snippet="$201,183 million",
            ),
            CitationItem(
                chunk_id=p2.chunk_id,
                citation_label="[^2]",
                ticker="AAPL",
                fiscal_year=2024,
                snippet="$96,169 million",
            ),
        ],
        has_sufficient_evidence=True,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [p1, p2])

    assert res.is_valid is True
    assert len(res.verified_citations) == 2
    assert len(res.invalid_citations) == 0
    assert len(res.errors) == 0


def test_hallucinated_chunk_id() -> None:
    """A citation referencing a non-retrieved chunk ID should fail closed."""
    real_p = _make_passage()
    fake_id = uuid.uuid4()

    answer = GroundedAnswer(
        answer="Apple reported massive secret profits [^1].",
        citations=[
            CitationItem(
                chunk_id=fake_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
            )
        ],
        has_sufficient_evidence=True,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [real_p])

    assert res.is_valid is False
    assert len(res.invalid_citations) == 1
    assert "references non-existent chunk ID" in res.errors[0]


def test_ticker_mismatch() -> None:
    """Claiming a passage is from AAPL when it is actually MSFT should fail."""
    msft_p = _make_passage(ticker="MSFT")

    answer = GroundedAnswer(
        answer="Apple cloud revenue doubled [^1].",
        citations=[
            CitationItem(
                chunk_id=msft_p.chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
            )
        ],
        has_sufficient_evidence=True,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [msft_p])

    assert res.is_valid is False
    assert len(res.invalid_citations) == 1
    assert "ticker mismatch" in res.errors[0]


def test_orphan_citation_marker() -> None:
    """Text mentioning [^3] with no matching citation item should produce an error."""
    p1 = _make_passage()

    answer = GroundedAnswer(
        answer="Confirmed figure [^1] and mysterious figure [^3].",
        citations=[
            CitationItem(
                chunk_id=p1.chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=2024,
            )
        ],
        has_sufficient_evidence=True,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [p1])

    assert res.is_valid is False
    assert any("marker [^3]" in err for err in res.errors)


def test_refusal_or_insufficient_evidence() -> None:
    """When the assistant refuses or states insufficient evidence, no citations are required."""
    answer = GroundedAnswer(
        answer="I cannot provide stock recommendations or price targets.",
        citations=[],
        has_sufficient_evidence=False,
        refusal_reason="Out of scope: stock advice",
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [])

    assert res.is_valid is True
    assert len(res.errors) == 0


def test_educational_financial_concept_answer() -> None:
    """General corporate finance concept questions with no citations should validate cleanly."""
    answer = GroundedAnswer(
        answer=(
            "**Capital budgeting** is the process corporate management uses to evaluate, plan, "
            "and prioritize long-term capital investments such as property, plant, and equipment (PPE). "
            "In SEC 10-K filings, these appear under Capital Expenditures in the Statement of Cash Flows."
        ),
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [])

    assert res.is_valid is True
    assert len(res.verified_citations) == 0
    assert len(res.invalid_citations) == 0
    assert len(res.errors) == 0


def test_educational_concept_with_coverage_bridge_citation() -> None:
    """An educational response that cites a specific 10-K example should verify the citation."""
    p = _make_passage(
        ticker="MSFT",
        fiscal_year=2024,
        text="Cash payments for property and equipment were $44,484 million in fiscal 2024.",
    )

    answer = GroundedAnswer(
        answer=(
            "Capital budgeting decisions appear as Capital Expenditures. For example, in FY2024, "
            "Microsoft reported $44,484 million in additions to property and equipment [^1]."
        ),
        citations=[
            CitationItem(
                chunk_id=p.chunk_id,
                citation_label="[^1]",
                ticker="MSFT",
                fiscal_year=2024,
                snippet="$44,484 million",
            )
        ],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [p])

    assert res.is_valid is True
    assert len(res.verified_citations) == 1
    assert len(res.invalid_citations) == 0
    assert len(res.errors) == 0


def test_non_financial_domain_refusal() -> None:
    """Non-financial queries (e.g. history, medicine, psychology) should validate cleanly as out-of-domain refusals."""
    answer = GroundedAnswer(
        answer=(
            "As Meridian Research's Document Assistant, I specialize exclusively in institutional equity research, "
            "SEC 10-K filing analysis, and corporate finance/accounting concepts. I cannot assist with non-financial topics "
            "such as psychology. Please feel free to ask questions regarding corporate finance or SEC 10-K disclosures."
        ),
        citations=[],
        has_sufficient_evidence=False,
        refusal_reason="Out of domain: non-financial topic",
    )

    validator = GroundingValidator(strict=True)
    res = validator.validate(answer, [])

    assert res.is_valid is True
    assert len(res.verified_citations) == 0
    assert len(res.invalid_citations) == 0
    assert len(res.errors) == 0


def test_analyst_productivity_utility_validation() -> None:
    """Analyst utilities (spelling checks, Excel formulas, financial math, conversational wrap-ups) validate cleanly without citations."""
    validator = GroundingValidator(strict=True)

    # 1. Spelling query
    spelling_answer = GroundedAnswer(
        answer="It is spelled renaissance (single 'n', double 's'). In finance, it commonly refers to Renaissance Technologies (RenTech).",
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )
    res_spelling = validator.validate(spelling_answer, [])
    assert res_spelling.is_valid is True
    assert len(res_spelling.errors) == 0

    # 2. Excel formula query
    formula_answer = GroundedAnswer(
        answer="Use the formula: =(A4/A1)^(1/3) - 1 to calculate 3-year CAGR in Excel.",
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )
    res_formula = validator.validate(formula_answer, [])
    assert res_formula.is_valid is True
    assert len(res_formula.errors) == 0

    # 3. Conversational wrap-up query
    closure_answer = GroundedAnswer(
        answer="Understood! I will be right here whenever you are ready for your next filing analysis.",
        citations=[],
        has_sufficient_evidence=True,
        refusal_reason=None,
    )
    res_closure = validator.validate(closure_answer, [])
    assert res_closure.is_valid is True
    assert len(res_closure.errors) == 0


# Apple FY2024 10-K, net sales by category, dollars in millions.
IPHONE = "| iPhone | $201,183 | -% | $200,583 | (2)% | $205,489 |"
SERVICES = "| Services (1) | 96,169 | 13% | 85,200 | 9% | 78,129 |"


def _quote(passage: RetrievedPassage, snippet: str, year: int = 2024) -> GroundedAnswer:
    return GroundedAnswer(
        answer="See the filing [^1].",
        citations=[
            CitationItem(
                chunk_id=passage.chunk_id,
                citation_label="[^1]",
                ticker="AAPL",
                fiscal_year=year,
                snippet=snippet,
            )
        ],
    )


@pytest.mark.parametrize(
    ("source", "quote"),
    [
        (IPHONE, IPHONE.replace("201,183", "999,999")),
        (IPHONE, IPHONE.replace("205,489", "205,499")),
        (IPHONE, IPHONE.replace("(2)%", "2%")),
        (IPHONE + "\n" + SERVICES, IPHONE.replace("$201,183", "96,169")),
        ("Sales were $201,183 million.", "Sales were $201,183 billion."),
        ("Sales declined by −$200 million.", "$200 million"),
        ("Change was (2)%", "2"),
        ("Loss was ($100)", "$100"),
        ("Sales were $201,183 million.", "$201"),
        ("Sales were $201,183 million.", "183 million"),
        ("Margin was 12.5%", "12"),
        ("Margin was 12.5%", "12.5"),
        (IPHONE, ""),
        (IPHONE, "  \n "),
        (IPHONE, "|"),
    ],
)
def test_invalid_quote_never_verified(source, quote):
    passage = _make_passage(text=source)
    answer = _quote(passage, quote)
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.invalid_citations == answer.citations
    assert not result.verified_citations
    assert any("snippet" in error for error in result.errors)


def test_quote_must_belong_to_cited_chunk():
    passage = _make_passage(text=IPHONE)
    passage.full_context_text = IPHONE + "\n[... Next Chunk 2 ...]\n" + SERVICES
    other = _make_passage(text=SERVICES)
    answer = _quote(passage, SERVICES)
    assert not GroundingValidator().validate(answer, [passage, other]).is_valid
    assert (
        GroundingValidator()
        .validate(_quote(other, SERVICES), [passage, other])
        .is_valid
    )


def test_fiscal_year_identifies_the_filing_not_the_comparison_column():
    passage = _make_passage(text=IPHONE)
    answer = _quote(passage, IPHONE, year=2023)
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert "year" in result.errors[0]
    assert not result.verified_citations
    header = "| Net sales | 2024 | Change | 2023 | Change | 2022 |"
    passage.text = header + "\n" + IPHONE
    answer = _quote(passage, passage.text.replace(" | ", "  |\t"))
    answer.answer = "In 2023 iPhone sales were $200,583 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


def test_non_strict_mode_still_excludes_mismatched_quotes():
    passage = _make_passage(text=IPHONE)
    answer = _quote(passage, SERVICES)
    result = GroundingValidator(strict=False).validate(answer, [passage])
    assert result.is_valid
    assert result.invalid_citations == answer.citations
    assert not result.verified_citations


def test_insufficient_evidence_flag_does_not_bypass_quote_validation():
    passage = _make_passage(text=IPHONE)
    answer = _quote(passage, SERVICES)
    answer.has_sufficient_evidence = False
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.invalid_citations == answer.citations


@pytest.mark.parametrize(
    "quote", ["($100)", "−$200 million", "12.5%", "$201,183", "2%"]
)
def test_intact_financial_notation(quote):
    passage = _make_passage(text=f"Change was {quote}.")
    result = GroundingValidator().validate(_quote(passage, quote), [passage])
    assert result.is_valid


@pytest.mark.parametrize(
    "claim",
    [
        "Apple reported $201 billion in sales.",
        "Microsoft Cloud revenue grew 23% in fiscal year 2024.",
        "Amazon expanded its logistics network.",
        "Inflation measures price growth. NVIDIA reported higher earnings.",
        "Alphabet increased capital spending.",
    ],
)
def test_issuer_claim_needs_evidence_even_without_retrieval(claim):
    result = GroundingValidator().validate(GroundedAnswer(answer=claim), [])
    assert not result.is_valid
    assert claim not in result.sanitized_answer


@pytest.mark.parametrize(
    "label",
    ["1", "[1]", "[^0]", "[^01]", "[^x]", "[^-1]", "[^2147483648]", "[^1] ", "[^١]"],
)
def test_invalid_citation_indices_are_never_publishable(label):
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.citations[0].citation_label = label
    answer.answer = "Apple sales rose " + label
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.invalid_citations == answer.citations
    assert not result.verified_citations


def test_duplicate_definitions_invalidate_both_even_in_diagnostic_mode():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.citations.append(answer.citations[0].model_copy())
    for strict in (True, False):
        result = GroundingValidator(strict=strict).validate(answer, [passage])
        assert result.is_valid == (not strict)
        assert not result.verified_citations
        assert result.invalid_citations == answer.citations
        assert any("duplicate" in error.lower() for error in result.errors)


@pytest.mark.parametrize(
    "text",
    [
        "Apple sales rose.",
        "Apple sales rose [^2].",
        "Apple sales rose.\n[^1]: filing",
        "Apple sales rose [^1]. Another claim [^bad].",
        "Apple sales rose [^1]. Another claim [^2",
        "Apple sales rose. Inflation measures price growth [^1].",
        "Apple sales rose [^1]. Microsoft reported record earnings.",
        "Apple sales rose [^1]. Revenue grew 12%.",
        "Apple sales rose [^1].\n| Services | $96,169 |",
        "Microsoft reported revenue [^1].",
    ],
)
def test_missing_misplaced_or_wrong_issuer_markers(text):
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = text
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.errors
    if "[^1]" not in text:
        assert not result.verified_citations


def test_repeated_reference_and_multiple_labels_are_allowed():
    apple = _make_passage()
    msft = _make_passage(ticker="MSFT", text="Microsoft reported cloud revenue.")
    answer = _quote(apple, apple.text)
    answer.citations.append(
        CitationItem(
            chunk_id=msft.chunk_id,
            citation_label="[^2]",
            ticker="MSFT",
            fiscal_year=2024,
            snippet=msft.text,
        )
    )
    answer.answer = (
        "Apple reported sales [^1]. Apple and Microsoft both reported revenue [^1][^2]."
    )
    result = GroundingValidator().validate(answer, [apple, msft])
    assert result.is_valid
    assert result.verified_citations == [
        c.model_copy(update={"section": "Item 7. MD&A"}) for c in answer.citations
    ]


@pytest.mark.parametrize(
    "text",
    [
        "I cannot give trading advice [^1].",
        "Apple revenue was $9 billion.",
        "Microsoft reported growth.",
    ],
)
def test_refusal_flags_do_not_hide_claims_or_markers(text):
    answer = GroundedAnswer(
        answer=text, has_sufficient_evidence=False, refusal_reason="Unavailable"
    )
    assert not GroundingValidator().validate(answer, []).is_valid


@pytest.mark.parametrize(
    "text",
    [
        "Apple has not reported this breakdown.",
        "I cannot verify Microsoft's reported revenue from these filings.",
        "I cannot provide a buy or sell rating for NVIDIA.",
    ],
)
def test_genuine_filing_refusal_can_name_an_issuer(text):
    answer = GroundedAnswer(answer=text, has_sufficient_evidence=False)
    assert GroundingValidator().validate(answer, [], requires_evidence=True).is_valid


def test_definition_with_percentage_and_separate_issuer_example():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = "For example, inflation of 2% means prices rose by 2%. Apple reported sales [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(
    "text",
    [
        "Apple makes smartphones.",
        "AAPL net sales were 201,183.",
        "Google operates a cloud business.",
        "The company had revenue of $30 million.",
        "AAPL net sales: 75.",
        "MSFT reported record revenue.",
    ],
)
def test_uncited_issuer_assertion_in_general_answer(text):
    answer = GroundedAnswer(answer="Inflation measures price growth. " + text)
    assert (
        not GroundingValidator().validate(answer, [], requires_evidence=False).is_valid
    )


def test_cited_claim_cannot_cover_an_unmarked_followup_sentence():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = "Apple reported sales [^1]. They grew 7%."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


def test_an_unused_definition_does_not_become_a_saved_citation():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.citations.append(
        answer.citations[0].model_copy(update={"citation_label": "[^2]"})
    )
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.verified_citations == [
        answer.citations[0].model_copy(update={"section": "Item 7. MD&A"})
    ]
    assert result.invalid_citations == answer.citations[1:]


def test_coverage_invitation_needs_no_filing_marker():
    answer = GroundedAnswer(answer="Would you like to see how Apple's revenue grew?")
    assert GroundingValidator().validate(answer, []).is_valid


@pytest.mark.parametrize(
    ("quote", "valid"),
    [
        ("Revenue increased $33.2 billion.", False),
        ("| In millions | 2024 | 2023 |\n| Revenue | $211,915 | $245,122 |", False),
        ("Revenue in 2024 was $245,122 billion.", False),
        ("Revenue in 2023 was $245,122 million.", False),
        ("Cost of sales in 2024 was $245,122 million.", False),
        ("| In millions | 2024 | 2023 |\n| Revenue | $245,122 | $211,915 |", True),
    ],
)
def test_reported_revenue_requires_supporting_excerpt(quote, valid):
    passage = _make_passage(ticker="MSFT", text=quote)
    answer = _quote(passage, quote)
    answer.citations[0].ticker = "MSFT"
    answer.answer = "Microsoft reported FY2024 revenue of $245,122 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid == valid


def test_calculation_must_not_pass_as_a_reported_total():
    passage = _make_passage(
        text="Services were $30 million and products were $70 million."
    )
    answer = _quote(passage, passage.text)
    answer.answer = "Calculated total: $30 million + $70 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid
    answer.answer = "Apple reported $100 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(
    ("year", "scale", "valid"),
    [
        (2024, "million", True),
        (2023, "million", False),
        (2024, "billion", False),
    ],
)
def test_flattened_table_cell(year, scale, valid):
    passage = _make_passage(text="Net sales (in millions):\niPhone, 2024 = $201,183.")
    passage.is_table = True
    answer = _quote(passage, "iPhone, 2024 = $201,183.")
    answer.answer = f"Apple reported iPhone sales of $201,183 {scale} in {year} [^1]."
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid == valid
    if valid:
        assert result.verified_citations[0].snippet == passage.text


@pytest.mark.parametrize(
    ("tail", "valid"),
    [
        ("Services, 2024 = 96,169.", True),
        ("Services, 2024 = 96,168.", False),
        ("Services, 2024 = 96", False),
        ("96,169.", False),
    ],
)
def test_resolve_complete_ordered_cells_only(tail, valid):
    source = (
        "Net sales (in millions):\niPhone, 2024 = $201,183. "
        "Mac, 2024 = $29,984. Services, 2024 = 96,169."
    )
    passage = _make_passage(text=source)
    passage.is_table = True
    answer = _quote(passage, "iPhone, 2024 = $201,183. ... " + tail)
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid == valid
    if valid:
        assert result.verified_citations[0].snippet == source


def test_flattened_revenue_total_with_original_filing_scale():
    cell = "Total, 2024 = $245,122."
    passage = _make_passage(text="Revenue, 2024 = . Product, 2024 = $64,773. " + cell)
    passage.is_table = True
    answer = _quote(passage, cell)
    answer.answer = "Apple reported FY2024 revenue of $245,122 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid
    passage.table_units = {("total", "2024", "245,122"): "millions"}
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid
    assert result.verified_citations[0].snippet == passage.text
    assert result.verified_citations[0].section.endswith("In millions")


@pytest.mark.parametrize(
    ("intro", "row", "valid"),
    [
        (
            "Apple reported the following net sales:",
            "- iPhone: $201 billion [^1]",
            True,
        ),
        ("Apple reported the following net sales:", "- iPhone: $201 billion", False),
        (
            "Microsoft reported the following net sales:",
            "- Phones: $201 billion [^1]",
            False,
        ),
        ("Apple reported record sales:", "- iPhone: $201 billion [^1]", False),
        ("Apple reported the following sales:", "Unrelated [^1]", False),
    ],
)
def test_list_introduction_requires_cited_issuer_figures(intro, row, valid):
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = intro + "\n\n" + row
    assert GroundingValidator().validate(answer, [passage]).is_valid == valid


def test_apple_list_with_separated_table_cells():
    passage = _make_passage(
        text="Net sales (in millions):\niPhone, 2024 = $201,183. Mac, 2024 = 29,984. Services (1), 2024 = 96,169."
    )
    passage.is_table = True
    answer = _quote(
        passage, "iPhone, 2024 = $201,183. ... Services (1), 2024 = 96,169."
    )
    answer.answer = (
        "In fiscal 2024, Apple reported the following net sales for its iPhone and Services categories:\n"
        "- iPhone: $201,183 million [^1]\n- Services: $96,169 million [^1]"
    )
    assert GroundingValidator().validate(answer, [passage]).is_valid
    answer.answer = answer.answer.removesuffix(" [^1]")
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(
    "tail,valid",
    [
        ("Services (1), 2024 = 96,169.", True),
        ("Services (1), 2024 = 96,168.", False),
        ("Services (1), 2024 = 96.", False),
        ("iPhone, 2024 = $201,183.", False),
    ],
)
def test_adjacent_model_cells_must_resolve_to_ordered_source_text(tail, valid):
    passage = _make_passage(
        text=(
            "Net sales (in millions):\niPhone, 2024 = $201,183. "
            "Mac, 2024 = 29,984. Services (1), 2024 = 96,169."
        )
    )
    passage.is_table = True
    answer = _quote(passage, "iPhone, 2024 = $201,183. " + tail)
    answer.answer = (
        "Apple's iPhone net sales were $201,183 million in fiscal 2024 [^1]. "
        "Services net sales for the same period were $96,169 million [^1]."
    )
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid == valid
    if valid:
        assert result.verified_citations[0].snippet == passage.text


@pytest.mark.parametrize(
    "equation,valid",
    [
        (
            "$245,122 million - $211,915 million = **$33,207 million** (Calculated)",
            True,
        ),
        ("$245,122 million - $211,915 million = $33,208 million (Calculated)", False),
        ("$245,122 million - $211,915 million = $33,207 billion (Calculated)", False),
        ("$245,123 million - $211,915 million = $33,208 million (Calculated)", False),
        ("$245,122 million - $211,915 million = $33,207 million", False),
    ],
)
def test_calculated_difference_requires_both_cited_inputs(equation, valid):
    passage = _make_passage(
        ticker="MSFT",
        text=(
            "Revenue (in millions):\nTotal, 2024 = $245,122. Total, 2023 = $211,915."
        ),
    )
    passage.is_table = True
    answer = _quote(passage, passage.text)
    answer.citations[0].ticker = "MSFT"
    answer.answer = (
        "According to the Microsoft FY2024 annual report, the calculation for the increase "
        "in total revenue from 2023 to 2024 is as follows:\n\n"
        "*   **Total Revenue (2024):** $245,122 million [^1]\n"
        "*   **Total Revenue (2023):** $211,915 million [^1]\n"
        "*   **Increase:** " + equation
    )
    assert GroundingValidator().validate(answer, [passage]).is_valid == valid
    answer.answer = answer.answer.replace("According to", "Based on")
    assert GroundingValidator().validate(answer, [passage]).is_valid == valid


def test_incorrect_plain_calculation_cannot_skip_checks():
    passage = _make_passage(
        text="Revenue in 2024 was $120 million. Revenue in 2023 was $100 million."
    )
    answer = _quote(passage, passage.text)
    answer.answer = (
        "Total Revenue (2024): $120 million [^1]\n"
        "Total Revenue (2023): $100 million [^1]\n"
        "Increase: $120 million - $100 million = $40 million (Calculated)"
    )
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("refusal", [False, True])
def test_excerpt_cannot_prove_silence_across_an_entire_filing(refusal):
    passage = _make_passage(text="iPhone net sales were relatively flat during 2024 compared to 2023.")
    answer = _quote(passage, passage.text)
    answer.has_sufficient_evidence = not refusal
    answer.answer = "Apple’s fiscal year 2024 10-K does not state that lunar eclipses caused changes in iPhone sales [^1]."
    validator = GroundingValidator()
    assert not validator.validate(answer, [passage]).is_valid
    answer.answer = "I cannot confirm this cause from the retrieved passages. " + passage.text.rstrip(".") + " [^1]."
    assert validator.validate(answer, [passage]).is_valid


def test_neighbor_row_requires_own_chunk_id():
    owner = _make_passage(text="Services net sales reached $96,169 million.")
    adjacent = _make_passage(text="iPhone sales reached $201 billion.")
    adjacent.document_id = owner.document_id
    adjacent.chunk_index = 0
    adjacent.full_context_text += "\n" + owner.text
    citation = CitationItem(
        chunk_id=adjacent.chunk_id, citation_label="[^1]", ticker="AAPL",
        fiscal_year=2024, snippet=owner.text,
    )
    answer = GroundedAnswer(
        answer="Services net sales reached $96,169 million [^1].",
        citations=[citation], has_sufficient_evidence=True,
    )
    validator = GroundingValidator(strict=True)
    assert not validator.validate(answer, [adjacent, owner]).is_valid
    answer.citations[0].chunk_id = owner.chunk_id
    assert validator.validate(answer, [adjacent, owner]).is_valid


@pytest.mark.parametrize(
    "quote",
    [
        "Revenue, 2023 = $100. Revenue, 2024 = $120.",
        "| Metric | 2024 | 2023 |\n|---|---|---|\n| Revenue | $120 | $100 |",
    ],
)
@pytest.mark.parametrize(
    ("claim", "valid"),
    [
        ("Revenue was $100 in FY2023 and $120 in FY2024", True),
        ("Revenue was $120 in FY2023 and $100 in FY2024", False),
        ("FY2024 revenue was $120 versus FY2023 revenue of $100", True),
        ("FY2024 revenue was $100 versus FY2023 revenue of $120", False),
        ("Revenue was $100 in FY2023 and $100 in FY2024", False),
    ],
)
def test_multi_year_amounts_stay_with_their_period(quote, claim, valid):
    passage = _make_passage(text=quote)
    answer = _quote(passage, quote)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    "quote",
    [
        "Operating margin, 2023 = 12%. Operating margin, 2024 = 15%.",
        "| Metric | 2024 | 2023 |\n|---|---|---|\n| Operating margin | 15% | 12% |",
    ],
)
@pytest.mark.parametrize(
    ("year", "valid"), [(2023, True), (2024, False), (2022, False)]
)
def test_margin_percentages_respect_year_columns(quote, year, valid):
    passage = _make_passage(text=quote)
    answer = _quote(passage, quote)
    answer.answer = f"Apple operating margin was 12% in FY{year} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("claim", "valid"), [
    ("Revenue from FY2023 to FY2024 was $100 and $2023", False),
    ("Revenue was $100 in FY2023 and $2023 in FY2024", True),
    ("FY2023 revenue was $2023", False),
])
def test_ambiguous_ranges_and_year_like_currency(claim, valid):
    passage = _make_passage(text="Revenue, 2023 = $100. Revenue, 2024 = $2023.")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("layout", ["flattened", "markdown"])
@pytest.mark.parametrize(
    ("label", "other", "claim", "valid"),
    [
        ("iPhone", "Mac", "iPhone sales were $100", True),
        ("iPhone", "Mac", "iPhone sales were $80", False),
        ("iPhone", "Mac", "Mac sales were $100", False),
        ("Services (1)", "iPad", "Services sales were $80", False),
        ("Amazon Web Services", "International", "AWS operating income was $100", True),
        ("Amazon Web Services", "International", "AWS operating income was $80", False),
        ("Google Cloud", "Google Search", "Google Cloud sales were $80", False),
        ("Operating income", "Net income", "Operating income was $80", False),
        ("Operating income", "Other adjustments", "Operating income was $80", False),
        ("Operating income", "Total operating expenses", "Operating income was $80", False),
        ("Income from operations", "Other adjustments", "Operating income was $100", True),
        ("Research and development", "Total operating expenses", "R&D was $80", False),
        ("Research and development", "Total operating expenses", "R&D was $100", True),
        ("Research and development", "Capitalized research and development", "R&D was $80", False),
        ("Operating income", "Net income", "Operating expenses were $100", False),
        ("Operating income", "Net income", "Income from operations was $80", False),
        ("Operating income", "Net income", "Income tax expense was $80", False),
        ("Net income", "Income before income taxes", "Net income was $80", False),
        ("Revenue", "Other adjustments", "Revenue was $80", False),
        ("Revenue", "Cost of revenue", "Revenue was $80", False),
        ("Revenue", "Cost of revenue", "Revenue was $100", True),
    ],
)
def test_amount_requires_matching_financial_row(layout, label, other, claim, valid):
    text = (
        f"{label}, 2024 = $100. {other}, 2024 = $80."
        if layout == "flattened"
        else f"| Item | 2024 | 2023 |\n|---|---|---|\n| {label} | $100 | $80 |\n| {other} | $80 | $100 |"
    )
    if "AWS" in claim:
        text = "Operating income:\n" + text
    elif "sales" in claim:
        text = "Net sales:\n" + text
    ticker = "AMZN" if "AWS" in claim else "GOOGL" if "Google" in claim else "AAPL"
    passage = _make_passage(text=text, ticker=ticker)
    answer = _quote(passage, text)
    answer.citations[0].ticker = ticker
    answer.answer = f"FY2024 {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    "claim,valid",
    [
        ("Total sales were $100", False),
        ("Total sales were $180", True),
        ("Mac sales were $100", False),
        ("Mac sales were $80", True),
    ],
)
def test_undated_claim_still_requires_matching_row(claim, valid):
    passage = _make_passage(
        text="| Net sales | 2024 |\n|---|---|\n| iPhone | $100 |\n| Mac | $80 |\n| Total sales | $180 |"
    )
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    "claim,valid",
    [
        ("Apple iPhone sales were $100", True),
        ("Apple Mac sales were $80", True),
        ("Apple iPhone sales were $80", False),
        ("Apple Mac sales were $100", False),
        ("FY2024 iPhone sales were $100", False),
        ("FY2023 Mac sales were $80", False),
    ],
)
def test_headerless_markdown_still_checks_rows(claim, valid):
    passage = _make_passage(text="Net sales:\n| iPhone | $100 | $90 |\n| Mac | $80 | $70 |")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    "header,valid",
    [
        ("| Item | FY2024 | FY2023 |", True),
        ("| Item | FY2023 | FY2024 |", False),
        ("| Item | 2024 | 2024 |", False),
        ("| Item | Current | Prior |", False),
    ],
)
def test_dated_table_claim_requires_unambiguous_header(header, valid):
    passage = _make_passage(text="Net sales:\n" + header + "\n| iPhone | $100 | $90 |")
    answer = _quote(passage, passage.text)
    answer.answer = "FY2024 iPhone sales were $100 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    "quote,valid",
    [
        ("| Item | 2024 | 2023 |\n| iPhone | $100 |", False),
        ("| Item | 2024 | 2023 |\n| Item | Prior | Current |\n| iPhone | $100 | $90 |", False),
        ("| Item | 2024 | 2023 |\n| iPhone | $100 ||", True),
        (
            "| Item | 2024 | 2023 |\n| Mac | $70 | $60 |\n\n| iPhone | $100 | $90 |",
            False,
        ),
        (
            "| Item | 2024 | 2023 |\n| Mac | $70 | $60 |\n| Item | 2023 | 2024 |\n| iPhone | $100 | $90 |",
            False,
        ),
    ],
)
def test_markdown_year_column_cannot_shift_or_leak_between_tables(quote, valid):
    quote = "Net sales:\n" + quote
    passage = _make_passage(text=quote)
    answer = _quote(passage, quote)
    answer.answer = "FY2024 iPhone sales were $100 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(
    ("text", "valid"),
    [
        ("Operating income, 2024 = . Total, 2024 = $100.", True),
        ("Net income, 2024 = . Total, 2024 = $100.", False),
        ("Operating income, 2024 = $80. Total, 2024 = $100.", False),
        ("Operating income:\n\nTotal, 2024 = $100.", False),
        ("Operating income:\nNet income:\nTotal, 2024 = $100.", False),
        ("| Operating income | 2024 |\n| Total | $100 |", True),
        ("| Other amounts | 2024 |\n| Total | $100 |", False),
        ("| Operating income | 2024 |\n| Adjustment | $100 |", False),
    ],
)
def test_total_requires_matching_measure_heading(text, valid):
    passage = _make_passage(text=text)
    answer = _quote(passage, text)
    answer.answer = "FY2024 operating income was $100 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("ticker,segment", [("AMZN", "AWS"), ("GOOGL", "Google Cloud")])
@pytest.mark.parametrize("template,valid", [
    ("{segment}, 2024 = $100.", False),
    ("| Operating income | 2024 |\n| Net sales | 2024 |\n| {segment} | $100 |", False),
    ("Operating income:\n\n| Segment | 2024 |\n| {segment} | $100 |", False),
    ("| Operating income | 2024 |\n| Segment | 2024 |\n| {segment} | $100 |", False),
    ("Operating income:\n| Segment | 2024 |\n|---|---|\n| {segment} | $100 |", True),
    ("Operating income:\n{segment}, 2024 = $100.", True),
    ("Net sales:\n{segment}, 2024 = $100.", False),
    ("| Segment | 2024 |\n| {segment} | $100 |", False),
    ("Operating income:\n| Segment | 2024 |\n| {segment} | $100 |", True),
    ("Net sales:\n| Segment | 2024 |\n| {segment} | $100 |", False),
    ("| Operating income | 2024 |\n| Net sales | |\n| {segment} | $100 |", False),
    ("| Segment | 2024 |\n| Operating income | |\n| {segment} | $100 |", True),
    ("| Segment | 2024 |\n| {segment} operating income | $100 |", True),
])
def test_segment_measure_requires_local_support(ticker, segment, template, valid):
    passage = _make_passage(ticker=ticker, text=template.format(segment=segment))
    answer = _quote(passage, passage.text)
    answer.citations[0].ticker = ticker
    answer.answer = f"FY2024 {segment} operating income was $100 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("source,claim,valid", [
    ("−$100", "$100", False),
    ("$100", "-$100", False),
    ("($100)", "$100", False),
    ("$100", "($100)", False),
    ("($100)", "−$100", True),
    ("$-100", "-$100", True),
    ("$100", "$-100", False),
    ("(12)%", "12%", False),
    ("(12)%", "-12%", True),
    ("(12%)", "12%", False),
    ("−12.5%", "12.5%", False),
    ("-25 bps", "25 bps", False),
    ("($1,250 million)", "-$1,250 million", True),
])
def test_claim_must_preserve_source_sign(source, claim, valid):
    passage = _make_passage(text=f"Change was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Change was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("text", [
    "Operating income, 2024 = ($100). Operating income, 2023 = $100.",
    "| Item | 2024 | 2023 |\n| Operating income | ($100) | $100 |",
])
@pytest.mark.parametrize("year,value,valid", [
    (2024, "$100", False), (2024, "-$100", True),
    (2023, "$100", True), (2023, "-$100", False),
])
def test_same_magnitude_opposite_signs_across_years(text, year, value, valid):
    passage = _make_passage(text=text)
    answer = _quote(passage, text)
    answer.answer = f"Operating income was {value} in FY{year} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("claim,valid", [
    ("- $100", True),
    ("- −$100", False),
])
def test_bullet_is_not_an_accounting_sign(claim, valid):
    passage = _make_passage(text="Change was $100.")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("value,valid", [("-12%", True), ("12%", False)])
def test_flattened_percentage_sign_is_specific_to_year(value, valid):
    passage = _make_passage(text="Operating margin, 2024 = (12)%. Operating margin, 2023 = 12%.")
    answer = _quote(passage, passage.text)
    answer.answer = f"FY2024 operating margin was {value} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("Operating loss was $100", "Operating profit was $100", False),
    ("Operating profit was $100", "Operating loss was $100", False),
    ("Net loss of $100", "Net income was $100", False),
    ("Net income was ($100)", "Net loss was $100", True),
    ("Net loss was $100", "Net income was −$100", True),
    ("A $100 loss", "A $100 profit", False),
    ("Sales declined by 12%", "Sales rose by 12%", False),
    ("Sales increased 12%", "Sales fell 12%", False),
    ("Sales declined by 12%", "Sales fell 12%", True),
    ("Sales fell to $100", "Sales rose to $100", False),
    ("Sales fell to $100", "Sales were $100", True),
    ("Operating loss narrowed to $10", "Operating profit was $10", False),
    ("Operating loss narrowed to $10", "Operating loss was $10", True),
    ("Operating loss narrowed by $10", "Operating loss widened by $10", False),
    ("Sales increased 12% and expenses fell 8%", "Expenses rose 8%", False),
    ("Sales increased 12% and expenses fell 8%", "Expenses declined 8%", True),
])
def test_direction_words_are_local_to_the_figure(source, claim, valid):
    passage = _make_passage(text=source + ".")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("text", [
    "Operating loss, 2024 = $100. Operating income, 2023 = $100.",
    "| Metric | 2024 | 2023 |\n| Operating loss | $100 | $80 |\n| Operating income | $80 | $100 |",
])
@pytest.mark.parametrize("claim,valid", [
    ("Operating income was $100", False),
    ("Operating income was −$100", True),
    ("Operating loss was $100", True),
    ("Operating loss was $80", False),
])
def test_loss_label_applies_only_to_matching_cell(text, claim, valid):
    passage = _make_passage(text=text)
    answer = _quote(passage, text)
    answer.answer = f"FY2024 {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("Sales did not increase by 12%", "Sales increased by 12%", False),
    ("Sales did not increase by 12%", "Sales fell by 12%", False),
    ("Sales rose 12%", "Sales did not rise 12%", False),
    ("Sales didn't rise 12%", "Sales rose 12%", False),
    ("Sales never reached $100", "Sales reached $100", False),
    ("Net income was not $100", "Net income was $100", False),
    ("Sales did not increase by 12%", "Sales did not increase by 12%", True),
    ("Sales did not rise 12% but expenses rose 12%", "Expenses rose 12%", True),
    ("Sales rose 12% and expenses fell 12%", "Sales fell 12%", False),
    ("Sales rose 12% and expenses fell 12%", "Expenses rose 12%", False),
    ("Sales rose 12% and expenses fell 12%", "Expenses fell 12%", True),
    ("Sales rose 12% and expenses fell 12%", "Sales fell 12% and expenses rose 12%", False),
    ("Sales rose 12% and expenses fell 12%", "Sales rose 12% and expenses fell 12%", True),
    ("iPhone sales rose 12% while Mac sales fell 12%", "Mac sales rose 12%", False),
    ("Sales rose 12% in FY2023. Sales fell 12% in FY2024", "Sales rose 12% in FY2024", False),
])
def test_figure_polarity_and_subject(source, claim, valid):
    passage = _make_passage(text=source + ".")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("excerpt", ["increase by 12%", "12%"])
def test_excerpt_cannot_crop_direct_negation(excerpt):
    passage = _make_passage(text="Sales did not increase by 12%.")
    answer = _quote(passage, excerpt)
    answer.answer = "Sales increased by 12% [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("Research and development rose 12%", "R&D increased 12%", True),
    ("Sales did not rise 12%", "Sales did not fall 12%", False),
    ("Sales rose 12% in FY2024 and expenses fell 8% in FY2023",
     "FY2024 sales rose 12% and expenses fell 8%", False),
    ("Sales rose 12% in FY2024 and expenses fell 8% in FY2024",
     "FY2024 sales rose 12% and expenses fell 8%", True),
])
def test_compound_figure_context(source, claim, valid):
    passage = _make_passage(text=source + ".")
    answer = _quote(passage, passage.text)
    answer.answer = claim + " [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("at least $100 million", "$100 million", False),
    ("at least $100 million", "at most $100 million", False),
    ("less than 12%", "12%", False),
    ("approximately $100 million", "$100 million", False),
    ("around $100 million", "about $100 million", True),
    ("more than 12%", "over 12%", True),
    ("no more than 12%", "up to 12%", True),
    ("more than 12%", "at least 12%", False),
    ("up to 12%", "less than 12%", False),
    ("below 12%", "above 12%", False),
    ("$100 million", "more than $100 million", False),
    ("$100 million", "approximately $100 million", True),
    ("≥12%", "at least 12%", True),
    ("≤12%", "12%", False),
    ("~12%", "12%", False),
])
def test_figure_qualifiers(source, claim, valid):
    passage = _make_passage(text=f"Change was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Change was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("prefix", ["at least ", "no more than ", "about ", "<"])
def test_numeric_excerpt_cannot_omit_bound(prefix):
    passage = _make_passage(text=f"Sales were {prefix}$100 million.")
    answer = _quote(passage, "$100 million")
    answer.answer = "Sales were $100 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("text", [
    "Operating margin, 2024 = ~12%. Operating margin, 2023 = 12%.",
    "| Metric | 2024 | 2023 |\n| Operating margin | ~12% | 12% |",
])
@pytest.mark.parametrize("year,valid", [(2024, False), (2023, True)])
def test_estimate_is_specific_to_year(text, year, valid):
    passage = _make_passage(text=text)
    answer = _quote(passage, text)
    answer.answer = f"FY{year} operating margin was 12% [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


def test_excerpt_cannot_turn_upper_limit_into_lower_limit():
    passage = _make_passage(text="Sales were no more than $100 million.")
    answer = _quote(passage, "more than $100 million")
    answer.answer = "Sales were more than $100 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("12% or more", "12%", False),
    ("12% or less", "at most 12%", True),
    ("12% or more", "at least 12%", True),
    ("12% or less", "12% or more", False),
    ("$100 million approximately", "$100 million", False),
    ("between 10% and 12%", "10%", False),
    ("between 10% and 12%", "12%", False),
    ("10% to 12%", "10%", False),
    ("10%–12%", "12%", False),
    ("$100-$120 million", "$100 to $120 million", True),
    ("10%-12%", "10%", False),
    ("10%-12%", "10% to 12%", True),
    ("10–12%", "10% to 12%", True),
    ("$100 to $120 million", "$100 million to $120 million", True),
    ("10–12%", "12%", False),
    ("$100 to $120 million", "$120 million", False),
    ("10% to 12%", "between 10% and 12%", True),
    ("10% to 12%", "12% to 10%", False),
    ("10% and 12%", "10% to 12%", False),
    ("10% to 12% or 15% to 18%", "10% to 18%", False),
])
def test_bounds_after_figures_and_ranges(source, claim, valid):
    passage = _make_passage(text=f"Guidance was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Guidance was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "excerpt"), [
    ("12% or more", "12%"),
    ("10% to 12%", "10%"),
    ("10% to 12%", "12%"),
    ("between 10% and 12%", "12%"),
])
def test_quote_cannot_remove_range_or_trailing_bound(source, excerpt):
    passage = _make_passage(text=f"Guidance was {source}.")
    answer = _quote(passage, excerpt)
    answer.answer = f"Guidance was {excerpt} [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


def test_complete_repeated_range_quote_is_allowed():
    passage = _make_passage(text="Prior guidance was 10% to 12%. New guidance was 10% to 12%.")
    answer = _quote(passage, "New guidance was 10% to 12%.")
    answer.answer = "New guidance was 10% to 12% [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


def test_historical_movement_is_not_a_range():
    passage = _make_passage(text="Operating margin rose from 10% to 12%.")
    answer = _quote(passage, passage.text)
    answer.answer = "Operating margin reached 12% [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("about 10% to 12%", "10% to 12%", False),
    ("approximately between 10% and 12%", "10% to 12%", False),
    ("roughly 10–12%", "about 10% to 12%", True),
    ("10% to 12% approximately", "10% to 12%", False),
    ("10% to 12% approximately", "about 10% to 12%", True),
    ("10% to 12%", "roughly 10% to 12%", True),
    ("10% to 12% or more", "10% to 12%", False),
    ("10% to 12% or more", "10% to 12% or less", False),
    ("10% to 12% or more", "10% to 12% or higher", True),
    ("at least $10 to $12 million", "at most $10 to $12 million", False),
    ("10% to about 12%", "10%", False),
    ("10% to about 12%", "10% to roughly 12%", True),
    ("10% to about 12%", "10% to 12%", False),
])
def test_qualified_ranges(source, claim, valid):
    passage = _make_passage(text=f"Guidance was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Guidance was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


def test_quote_cannot_remove_estimate_before_between():
    passage = _make_passage(text="Guidance was roughly between 10% and 12%.")
    answer = _quote(passage, "between 10% and 12%")
    answer.answer = "Guidance was 10% to 12% [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("€10 to €12 million", "$10 to $12 million", False),
    ("£10–12 million", "€10–12 million", False),
    ("¥10 to ¥12 billion", "¥10 to $12 billion", False),
    ("$10 to €12 million", "€10 to $12 million", False),
    ("10 to 12 million", "$10 to $12 million", False),
    ("$10 to $12 million", "10 to 12 million", False),
    ("$10–12 million", "$10 million to $12 million", True),
    ("€ 10 to € 12 billion", "€10–12 billion", True),
    ("about £10–12 million", "£10 to £12 million", False),
    ("£10–12 million", "roughly £10 to £12 million", True),
])
def test_range_currency(source, claim, valid):
    passage = _make_passage(text=f"Guidance was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Guidance was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("excerpt", "unit"), [
    ("$10 to $12", "million"),
    ("€100", "billion"),
    ("£12", "trillion"),
    ("$25", "M"),
    ("10 to 12", "bps"),
])
def test_quote_cannot_drop_financial_unit(excerpt, unit):
    passage = _make_passage(text=f"Guidance was {excerpt} {unit}.")
    answer = _quote(passage, excerpt)
    answer.answer = f"Guidance was {excerpt} [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("€100 million", "$100 million", False),
    ("¥100", "£100", False),
    ("£ 100 billion", "£100 billion", True),
    ("about €100 million", "roughly $100 million", False),
    ("at least £100", "£100 or more", True),
    ("-$100", "-€100", False),
    ("(€100)", "-€100", True),
    ("€100 million or $200 million", "$100 million", False),
])
def test_individual_currency(source, claim, valid):
    passage = _make_passage(text=f"Revenue was {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Revenue was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("table", [
    "| Metric | 2024 | 2023 |\n| Revenue | €100 | $100 |",
    "Revenue, 2024 = €100. Revenue, 2023 = $100.",
    "| Metric | 2024 |\n| Revenue | €100 |\n| Operating income | $100 |",
    "Revenue, 2024 = €100. Operating income, 2024 = $100.",
])
@pytest.mark.parametrize(("amount", "valid"), [("$100", False), ("€100", True)])
def test_currency_matches_selected_row_and_year(table, amount, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Revenue was {amount} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("EUR 100", "USD 100", False),
    ("100 million EUR", "USD 100 million", False),
    ("100 million EUR", "€100 million", True),
    ("GBP 100", "£100", True),
    ("CAD 100", "USD 100", False),
    ("$100 CAD", "CAD 100", True),
    ("$100 CAD", "$100 USD", False),
    ("¥100 JPY", "CNY 100", False),
    ("$100", "USD 100", False),
    ("EUR 100 USD", "EUR 100", False),
    ("JPY 100", "CNY 100", False),
    ("INR 100", "₹100", True),
    ("₹100", "USD 100", False),
    ("approximately USD 100", "USD 100", False),
    ("USD 100", "100 USD", True),
    ("EUR 10 to 12 million", "USD 10 to 12 million", False),
    ("10–12 million EUR", "€10 to €12 million", True),
    ("(USD 100)", "-100 USD", True),
    ("| Metric | 2024 |\n| Revenue | CAD 100 |", "USD 100", False),
    ("Revenue, 2024 = EUR 100.", "USD 100", False),
])
def test_currency_codes(source, claim, valid):
    if "|" not in source and "=" not in source:
        source = f"Revenue was {source}."
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = f"Revenue was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("source", ["EUR 100 million", "100 million EUR"])
def test_excerpt_retains_currency_code(source):
    passage = _make_passage(text=source)
    answer = _quote(passage, "100 million")
    answer.answer = "Revenue was 100 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("table", [
    "| Metric (USD) | 2024 |\n| Revenue (EUR) | 100 |",
    "| Metric (USD) | 2024 |\n| Revenue | EUR 100 |",
    "| Metric | 2024 |\n| Results (EUR) | |\n| Revenue | 100 |",
    "Amounts in USD:\nRevenue (EUR), 2024 = 100.",
    "Amounts in EUR:\n| Metric | 2024 |\n| Revenue | 100 |",
    "| Metric (EUR) | 2024 |\n| Revenue | 100 |",
    "| Metric | 2024 |\n| Revenue (EUR) | 100 |",
    "Amounts in EUR:\nRevenue, 2024 = 100.",
    "Revenue (EUR), 2024 = 100.",
    "| Metric (USD) | 2023 |\n| Revenue | 100 |\n| Metric (EUR) | 2024 |\n| Revenue | 100 |",
])
@pytest.mark.parametrize(("code", "valid"), [("USD", False), ("EUR", True)])
def test_table_currency_context(table, code, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Revenue was {code} 100 in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("table", "valid"), [
    ("| Metric (USD/EUR) | 2024 |\n| Revenue | 100 |", False),
    ("| Metric (EUR) | 2023 |\n| Revenue | 99 |\n| Metric | 2024 |\n| Revenue | 100 |", True),
    ("Prior figures used EUR.\n| Metric | 2024 |\n| Revenue | 100 |", True),
])
def test_table_currency_scope(table, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = "Revenue was USD 100 in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("prefix", "excerpt"), [
    ("Amounts in EUR:\n", "| Metric | 2024 |\n| Revenue | 100 |"),
    ("Amounts in EUR:\n", "Revenue, 2024 = 100."),
    ("Amounts in EUR:\n", "Revenue,  2024 = 100."),
    ("| Metric (EUR) | 2024 |\n", "| Revenue | 100 |"),
    ("| Metric | 2024 |\n| Results (EUR) | |\n", "| Revenue | 100 |"),
    ("Amounts in EUR:\nOther, 2024 = 50. ", "Revenue, 2024 = 100."),
])
def test_quote_requires_table_currency_heading(prefix, excerpt):
    passage = _make_passage(text=prefix + excerpt.replace("  ", " "))
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was USD 100 [^1]."
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.invalid_citations


@pytest.mark.parametrize("prefix", [
    "Amounts in EUR:\n\n",
    "Prior figures used EUR.\n",
    "| Metric (EUR) | 2023 |\n| Revenue | 80 |\n",
])
def test_previous_currency_heading_does_not_block_new_table(prefix):
    excerpt = "| Metric | 2024 |\n| Revenue | 100 |"
    passage = _make_passage(text=prefix + excerpt)
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was USD 100 in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


def test_repeated_row_cannot_hide_currency_heading():
    row = "Revenue, 2024 = 100."
    passage = _make_passage(text=f"{row}\n\nAmounts in EUR:\n{row}")
    answer = _quote(passage, row)
    answer.answer = "Revenue was USD 100 [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("prefix", "excerpt"), [
    ("Amounts in millions ", "reported:\n| Metric | 2024 |\n| Revenue | $100 |"),
    ("Amounts in millions:\n", "| Metric | 2024 |\n| Revenue | $100 |"),
    ("| Metric (in millions) | 2024 |\n", "| Revenue | $100 |"),
    ("| Metric | 2024 |\n| Results (in trillions) | |\n", "| Revenue | $100 |"),
    ("Revenue (in millions):\n", "Revenue, 2024 = $100."),
    ("Revenue (in millions):\nOther, 2024 = 50. ", "Revenue,  2024 = $100."),
])
def test_table_quote_cannot_drop_scale(prefix, excerpt):
    passage = _make_passage(text=prefix + excerpt.replace("  ", " "))
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was $100 billion [^1]."
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.invalid_citations


@pytest.mark.parametrize("prefix", [
    "Amounts in billions:\n",
    "Amounts in millions:\n\nAmounts in billions:\n",
    "| Metric (in millions) | 2023 |\n| Revenue | 80 |\nAmounts in billions:\n",
])
def test_complete_scale_caption_is_accepted(prefix):
    excerpt = "Amounts in billions:\n| Metric | 2024 |\n| Revenue | $100 |"
    passage = _make_passage(text=prefix + excerpt.split("\n", 1)[1])
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was $100 billion in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("table", [
    "| Metric (in millions) | 2023 |\n| Revenue | $100 |\n| Metric (in billions) | 2024 |\n| Revenue | $100 |",
    "Amounts in millions:\n| Metric | 2023 |\n| Revenue | $100 |\nAmounts in billions:\n| Metric | 2024 |\n| Revenue | $100 |",
    "| Metric (in millions) | 2024 |\n| Results (in billions) | |\n| Revenue | $100 |",
    "| Metric (in millions) | 2024 |\n| Revenue (in billions) | $100 |",
    "Amounts in millions:\nRevenue, 2023 = $100.\nAmounts in billions:\nRevenue, 2024 = $100.",
    "Amounts in millions:\nRevenue (in billions), 2024 = $100.",
    "| Metric (in millions) | 2024 |\n| Revenue | $100 billion |",
    "Amounts in millions:\nRevenue, 2024 = $100 billion.",
    "| Metric (in billions) | 2024 |\n| Costs (in millions) | $100 |\n| Revenue | $100 |",
    "Amounts in billions:\nCosts (in millions), 2024 = $100. Revenue, 2024 = $100.",
])
@pytest.mark.parametrize(("scale", "valid"), [("million", False), ("billion", True)])
def test_scale_belongs_to_selected_table_row(table, scale, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Revenue was $100 {scale} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("Revenue was $100 thousand.", "$100", False),
    ("Revenue was $100.", "$100 thousand", False),
    ("Revenue was $5–10K.", "$5 to $10 thousand", True),
    ("Revenue was $10K.", "$10 thousand", True),
    ("Revenue was $100K.", "$100 thousand", True),
    ("Revenue was $100k.", "$100", False),
    ("Revenue was $100 thousand.", "$100K", True),
    ("Revenue was $100 to $120 thousand.", "$100 to $120", False),
    ("Revenue was $100–120K.", "$100 to $120 thousand", True),
    ("| Metric (in thousands) | 2024 |\n| Revenue | $100 |", "$100 million", False),
    ("| Metric (in thousands) | 2024 |\n| Revenue | $100 |", "$100 thousand", True),
    ("Amounts in thousands:\nRevenue, 2024 = $100.", "$100", False),
    ("Amounts in thousands:\nRevenue, 2024 = $100.", "$100 thousand", True),
])
def test_thousand_scale(source, claim, valid):
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = f"Revenue was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("source", ["$100 thousand", "$100 K"])
def test_quote_preserves_thousand_scale(source):
    passage = _make_passage(text=source)
    answer = _quote(passage, "$100")
    answer.answer = "Revenue was $100 [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("heading", ["| Revenue (in thousands) | 2024 |",
                                     "Revenue (in thousands):\n| Metric | 2024 |"])
def test_recover_thousands_from_original_table(heading):
    from app.retrieval.table_units import table_units

    passage = _make_passage(text="Revenue, 2024 = $12,345.")
    passage.is_table = True
    passage.table_units = table_units(heading + "\n| Revenue | $12,345 |")
    answer = _quote(passage, passage.text)
    answer.answer = "Revenue was $12,345 thousand in FY2024 [^1]."
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid
    assert result.verified_citations[0].section.endswith("In thousands")


def test_filing_reference_is_not_ten_thousand():
    passage = _make_passage(text="Revenue was $100 million.")
    answer = _quote(passage, passage.text)
    answer.answer = "The 10K reported revenue of $100 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("12%", "12 percent", True),
    ("12 percent points", "12%", False),
    ("10 basis   points", "10 bps", True),
    ("12 percent", "12%", True),
    ("12%", "12 percentage points", False),
    ("12 percentage points", "12 percent", False),
    ("12 basis points", "12 percentage points", False),
    ("12 basis points", "12 bps", True),
    ("1 bp", "1 basis point", True),
    ("1 percentage point", "1 pp", True),
    ("2 pp", "2 bps", False),
    ("12 bps", "15 basis points", False),
    ("12%", "15 percent", False),
    ("1 percentage point", "100 basis points", False),
    ("10 to 12 basis points", "10–12 bps", True),
    ("10–12%", "10 to 12 percentage points", False),
    ("about 10 basis points", "10 basis points", False),
    ("10 percentage points or more", "at least 10 pp", True),
])
def test_rate_units(source, claim, valid):
    passage = _make_passage(text=f"Margin rose by {source}.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Margin rose by {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("table", [
    "| Metric | 2024 | 2023 |\n| Margin | 10 basis points | 10% |",
    "Margin, 2024 = 10 basis points. Margin, 2023 = 10%.",
])
@pytest.mark.parametrize(("claim", "valid"), [
    ("10 bps", True), ("10 percentage points", False), ("10 percent", False),
])
def test_rate_units_by_year(table, claim, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Margin was {claim} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("unit", ["percent", "basis points", "percentage points", "pp"])
def test_excerpt_cannot_omit_rate_unit(unit):
    passage = _make_passage(text=f"Margin rose by 12 {unit}.")
    answer = _quote(passage, "Margin rose by 12")
    answer.answer = "Margin rose by 12 [^1]."
    assert GroundingValidator().validate(answer, [passage]).invalid_citations


@pytest.mark.parametrize(("table", "expected"), [
    ("Changes in basis points:\n| Metric | 2024 |\n| Margin | 10 |", "bps"),
    ("| Metric (bps) | 2024 |\n| Margin | 10 |", "bps"),
    ("| Metric | 2024 |\n| Margin (%) | 10 |", "%"),
    ("| Metric | 2024 |\n| Changes (pp) | |\n| Margin | 10 |", "pp"),
    ("Changes in percentage points:\nMargin, 2024 = 10.", "pp"),
    ("Margin (percent), 2024 = 10.", "%"),
    ("Changes in bps:\nMargin (pp), 2024 = 10.", "pp"),
    ("| Metric (bps) | 2024 |\n| Margin | 10% |", "%"),
    ("| Metric (bps) | 2023 |\n| Margin | 10 |\n| Metric | 2024 |\n| Margin | 10 |", None),
    ("Margin, 2024 = 10.", None),
    ("Changes in bps:\nMargin, 2024 = $10.", None),
    ("| Metric (bps) | 2024 |\n| Margin | $10 |", None),
    ("| Metric (bps) (%) | 2024 |\n| Margin | 10 |", None),
    ("Changes in bps:\nMargin, 2023 = 10.\nChanges in percent:\nMargin, 2024 = 10.", "%"),
])
@pytest.mark.parametrize("unit", ["%", "pp", "bps"])
def test_rate_heading_selected_for_cell(table, expected, unit):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Margin was 10 {unit} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid == (unit == expected)


@pytest.mark.parametrize("excerpt", ["Margin, 2024 = 10.", "| Metric | 2024 |\n| Margin | 10 |"])
def test_rate_caption_must_be_quoted(excerpt):
    passage = _make_passage(text="Changes in basis points:\n" + excerpt)
    answer = _quote(passage, excerpt)
    answer.answer = "Margin was 10 bps in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).invalid_citations


@pytest.mark.parametrize(("header", "claim", "valid"), [
    ("2024 (%) | 2023 (bps)", "10% in FY2024", True),
    ("2024 (%) | 2023 (bps)", "10 bps in FY2024", False),
    ("2024 (%) | 2023 (bps)", "10 basis points in FY2023", True),
    ("2024 (%) | 2023 (bps)", "10% in FY2023", False),
    ("FY2024 (percentage points) | FY2023 (%)", "10 pp in FY2024", True),
    ("2024 (USD millions) | 2023 (EUR billions)", "USD 10 million in FY2024", True),
    ("2024 (USD millions) | 2023 (EUR billions)", "USD 10 billion in FY2024", False),
    ("2024 (USD millions) | 2023 (EUR billions)", "EUR 10 million in FY2024", False),
    ("2024 (USD millions) | 2023 (EUR billions)", "EUR 10 billion in FY2023", True),
    ("2024 (USD) | 2023 (EUR)", "USD 10 in FY2024", True),
    ("2024 (USD) | 2023 (EUR)", "GBP 10", False),
    ("2024 (in thousands) | 2023 (in millions)", "$10 thousand in FY2024", True),
    ("2024 (in thousands) | 2023 (in millions)", "$10 billion", False),
    ("2024 (%) | 2024 (bps)", "10% in FY2024", False),
    ("2024 (forecast) | 2023 (%)", "10% in FY2024", False),
])
def test_units_in_year_columns(header, claim, valid):
    table = f"| Metric | {header} |\n| Revenue | 10 | 10 |"
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Revenue was {claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("header", ["FY2024 (%)", "2024 (USD millions)", "2024 (EUR)"])
def test_quote_keeps_year_column_units(header):
    row = "| Revenue | 10 |"
    passage = _make_passage(text=f"| Metric | {header} |\n{row}")
    answer = _quote(passage, row)
    answer.answer = "Revenue was GBP 10 [^1]."
    assert GroundingValidator().validate(answer, [passage]).invalid_citations


@pytest.mark.parametrize("header", [
    "2024 (forecast)", "FY2024E", "2024F", "2024 (Estimated)",
    "Projected FY2024", "2024 guidance", "Forecast", "2024E (USD millions)", "2024 (E)", "2024 (F)",
])
def test_forecast_column_cannot_establish_reported_revenue(header):
    table = f"| Metric | 2023 | {header} |\n| Revenue | $80 | $100 |"
    passage = _make_passage(text=table)
    for amount, valid in [("$100", False), ("$80", True)]:
        answer = _quote(passage, table)
        answer.answer = f"Reported revenue was {amount} [^1]."
        assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("header", ["2024 (forecast)", "FY2024E", "2024F", "Projected FY2024"])
def test_cannot_crop_forecast_column_header(header):
    row = "| Revenue | $100 |"
    passage = _make_passage(text=f"| Metric | {header} |\n{row}")
    answer = _quote(passage, row)
    answer.answer = "Reported revenue was $100 [^1]."
    assert GroundingValidator().validate(answer, [passage]).invalid_citations


@pytest.mark.parametrize("header", ["2024 (Actual)", "FY2024 Actual", "2024A", "2024 (reported)"])
@pytest.mark.parametrize(("amount", "valid"), [("$80", True), ("$100", False)])
def test_actual_and_forecast_same_year(header, amount, valid):
    table = f"| Metric | {header} | 2024E |\n| Revenue | $80 | $100 |"
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Revenue was {amount} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("crop", [False, True])
def test_forecast_table_label_applies_to_all_years(crop):
    row = "| Revenue | $80 | $100 |"
    table = f"| Forecast | 2023 | 2024 |\n{row}"
    passage = _make_passage(text=table)
    answer = _quote(passage, row if crop else table)
    answer.answer = "Reported revenue was $100 [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("prefix", "row"), [
    ("Forecast:\n", "| Metric | 2024 |\n| Revenue | $100 |"),
    ("Projected results:\n", "| Revenue | $100 |"),
    ("| Metric | 2024 |\n| Guidance | |\n", "| Revenue | $100 |"),
    ("Outlook:\n", "Revenue, 2024 = $100."),
    ("Forecast, 2024 = . ", "Revenue, 2024 = $100."),
    ("Projected ", "Revenue, 2024 = $100."),
])
@pytest.mark.parametrize("crop", [False, True])
def test_table_forecast_context(prefix, row, crop):
    passage = _make_passage(text=prefix + row)
    answer = _quote(passage, row if crop else passage.text)
    answer.answer = "Reported revenue was $100 [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("table", [
    "| Metric | 2024 |\n| Revenue (forecast) | $100 |\n| Revenue | $80 |",
    "| Metric | 2024 |\n| Guidance | |\n| Revenue | $100 |\n| Actual | |\n| Revenue | $80 |",
    "Forecast:\nRevenue, 2024 = $100.\nActual:\nRevenue, 2024 = $80.",
    "Projected revenue, 2024 = $100. Revenue, 2024 = $80.",
    "Forecast:\n| Metric | 2024 |\n| Revenue | $100 |\nActual:\n| Metric | 2024 |\n| Revenue | $80 |",
])
@pytest.mark.parametrize(("amount", "valid"), [("$100", False), ("$80", True)])
def test_forecast_and_actual_rows(table, amount, valid):
    passage = _make_passage(text=table)
    answer = _quote(passage, table)
    answer.answer = f"Reported revenue was {amount} in FY2024 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


def test_actual_excerpt_after_forecast_section():
    row = "| Revenue | $80 |"
    passage = _make_passage(text=(
        "| Metric | 2024 |\n| Forecast | |\n| Revenue | $100 |\n| Actual | |\n" + row
    ))
    answer = _quote(passage, row)
    answer.answer = "Reported revenue was $80 [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("source", [
    "Projected revenue was $100 million.",
    "Revenue is expected to reach $100 million.",
    "Management forecasts revenue of $100 million.",
    "Revenue guidance was $100 million.",
    "We anticipate revenue of $100 million.",
    "Revenue will be $100 million.",
    "Revenue was $100 million (forecast).",
    "Revenue is projected to be $100 million and expenses $50 million.",
])
def test_prose_forecast_is_not_reported_revenue(source):
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = "Reported revenue was $100 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("source", "excerpt"), [
    ("Projected revenue was $100 million.", "revenue was $100 million"),
    ("We expect revenue of $100 million.", "revenue of $100 million"),
    ("Revenue guidance was $100 million.", "$100 million"),
    ("Revenue was $100 million (forecast).", "Revenue was $100 million"),
])
def test_numeric_excerpt_cannot_hide_forecast(source, excerpt):
    passage = _make_passage(text=source)
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was $100 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).invalid_citations


@pytest.mark.parametrize(("source", "claim", "valid"), [
    ("Projected revenue was $100 million.", "Projected revenue was $100 million", True),
    ("Revenue was $100 million.", "Projected revenue was $100 million", False),
    ("Revenue was $100 million, above expectations.", "Revenue was $100 million", True),
    ("Revenue was $100 million as expected.", "Revenue was $100 million", True),
    ("Revenue guidance was $100 million but revenue was $80 million.", "Revenue was $80 million", True),
    ("Revenue guidance was $100 million but revenue was $80 million.", "Revenue was $100 million", False),
    ("Revenue was $100 million. We forecast revenue of $80 million.", "Revenue was $100 million", True),
])
def test_prose_forecast_scope(source, claim, valid):
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = f"{claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("source", "excerpt"), [
    ("Revenue was $80 million. Forecast revenue was $100 million.", "Revenue was $80 million."),
    ("We expect revenue of $100 million. Revenue was $80 million.", "Revenue was $80 million."),
    ("We forecast $100 million but revenue was $80 million.", "revenue was $80 million."),
])
def test_actual_excerpt_next_to_forecast(source, excerpt):
    passage = _make_passage(text=source)
    answer = _quote(passage, excerpt)
    answer.answer = "Revenue was $80 million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize("source", [
    "Revenue was $80 million versus projected revenue of $100 million.",
    "Revenue was $80 million, compared with a forecast of $100 million.",
    "Revenue was $80 million against guidance of $100 million.",
    "Revenue was $80 million, below the $100 million forecast.",
    "Revenue was $80 million, short of the projected $100 million.",
    "Projected revenue was $100 million, compared to actual revenue of $80 million.",
    "Revenue guidance was $100 million versus reported revenue of $80 million.",
])
@pytest.mark.parametrize(("claim", "valid"), [
    ("Revenue was $80 million", True),
    ("Revenue was $100 million", False),
    ("Projected revenue was $100 million", True),
    ("Projected revenue was $80 million", False),
])
def test_forecast_comparison_keeps_amounts_separate(source, claim, valid):
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = f"{claim} [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize("relation", ["below", "above", "short of"])
def test_forecast_difference_is_not_actual_revenue(relation):
    source = f"Revenue was $80 million {relation} the forecast of $100 million."
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = "Revenue was $80 million [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


@pytest.mark.parametrize(("actual", "forecast", "valid"), [(80, 100, True), (100, 80, False)])
def test_mixed_claim_preserves_actual_and_forecast(actual, forecast, valid):
    source = "Revenue was $80 million versus projected revenue of $100 million."
    passage = _make_passage(text=source)
    answer = _quote(passage, source)
    answer.answer = f"Revenue was ${actual} million versus projected revenue of ${forecast} million [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is valid


@pytest.mark.parametrize(("change", "reason"), [
    ({"citation_label": "private-label"}, "invalid_label"),
    ({"citation_label": "[^2]"}, "unused_label"),
    ({"chunk_id": uuid.uuid4()}, "unknown_chunk"),
    ({"ticker": "private-issuer"}, "issuer_mismatch"),
    ({"fiscal_year": 2023}, "filing_year_mismatch"),
    ({"snippet": "..."}, "empty_excerpt"),
    ({"snippet": "private-invention"}, "excerpt_not_found"),
    ({"snippet": "$10"}, "excerpt_boundary"),
    ({"snippet": "$100 million"}, "cropped_qualification"),
    ({"snippet": "| Revenue | 100 |"}, "missing_table_context"),
])
def test_citation_diagnostics_are_fixed_and_private(change, reason, monkeypatch):
    from unittest.mock import Mock

    from app.grounding import validator

    log = Mock()
    monkeypatch.setattr(validator, "logger", log)
    passage = _make_passage(text="Private about $100 million.\nAmounts in EUR:\n| Revenue | 100 |")
    answer = _quote(passage, "Private about $100 million.")
    answer.citations[0] = answer.citations[0].model_copy(update=change)
    result = GroundingValidator().validate(answer, [passage])
    expected = {
        "invalid_label": "positive integer",
        "unused_label": "remove the unused",
        "unknown_chunk": "chunk ID",
        "issuer_mismatch": "issuer",
        "filing_year_mismatch": "filing year",
        "empty_excerpt": "source words",
        "excerpt_not_found": "continuous excerpt",
        "excerpt_boundary": "complete words",
        "cropped_qualification": "qualifying language",
        "missing_table_context": "table heading",
    }
    assert len(result.correction_hints) == (2 if reason in {"invalid_label", "unused_label"} else 1)
    assert expected[reason] in result.correction_hints[0]
    assert "private" not in result.correction_hints[0].lower()
    assert result.citation_failures == {reason: 1}
    assert result.failure_reason == "citation"
    assert result.sanitized_answer == validator.WITHHOLDING_MESSAGES["citation"]
    log.warning.assert_called_once_with(
        "citation_rejected", phase="offline", reasons={reason: 1}, verified=0
    )
    assert "private" not in str(log.mock_calls).lower()
    assert str(passage.chunk_id) not in str(log.mock_calls)


def test_rejections_count_each_definition_once():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    item = answer.citations[0]
    answer.citations.extend([item, item.model_copy(update={"citation_label": "[^2]"})])
    result = GroundingValidator().validate(answer, [passage])
    assert len(result.correction_hints) == 2
    assert "[^1]" in result.correction_hints[0]
    assert "one definition" in result.correction_hints[0]
    assert result.citation_failures == {"duplicate_label": 2, "unused_label": 1}
    assert sum(result.citation_failures.values()) == len(result.invalid_citations)


@pytest.mark.parametrize("marker", ["[^3]", "[^2147483647]", "[^2147483648]", "[^private]"])
def test_missing_marker_guidance_only_names_valid_indices(marker):
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = f"Apple reported revenue [^1] {marker} {marker}."
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert not result.citation_failures
    assert len(result.correction_hints) == 1
    hint = result.correction_hints[0]
    if marker in {"[^3]", "[^2147483647]"}:
        assert hint.startswith(f"{marker}: add a matching citation item")
    else:
        assert marker not in hint
        assert "positive integer" in hint


def test_missing_marker_feedback_is_bounded_but_all_errors_are_checked():
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    answer.answer = "Apple revenue [^1] [^10] [^2] [^3] [^4] [^5] [^6]."
    result = GroundingValidator().validate(answer, [passage])
    assert [hint.split(":")[0] for hint in result.correction_hints] == [
        "[^2]", "[^3]", "[^4]", "[^5]", "[^6]"
    ]
    assert any("marker [^10]" in error for error in result.errors)
    assert not result.is_valid


@pytest.mark.parametrize("claim", [
    "Microsoft reported private revenue [^1].",
    "Apple and Microsoft reported private revenue [^1].",
    "Microsoft reported the following revenue:\n- Private revenue $100 [^1].",
])
def test_verified_source_on_wrong_claim_names_only_missing_issuer(claim):
    passage = _make_passage(text="Apple reported private revenue $100.")
    answer = _quote(passage, passage.text)
    answer.answer = claim
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert not result.citation_failures
    assert len(result.correction_hints) == 1
    hint = result.correction_hints[0]
    assert "MSFT" in hint and "[^1]" in hint
    assert "AAPL" not in hint and "private" not in hint.lower()


@pytest.mark.parametrize("extra", ["", "[^2147483648]", "[^private]"])
def test_figure_feedback_targets_only_verified_markers_on_failed_claim(extra):
    passage = _make_passage(text="Apple revenue was $100 million.")
    answer = _quote(passage, passage.text)
    answer.citations.append(answer.citations[0].model_copy(update={"citation_label": "[^2]"}))
    answer.answer = (
        "Apple revenue was $100 million [^1].\n"
        f"Apple revenue was $987 million [^2]{extra}."
    )
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid and result.failure_reason == "figure"
    assert not result.citation_failures
    hints = [hint for hint in result.correction_hints if "Recheck figures" in hint]
    assert len(hints) == 1
    assert "[^2]" in hints[0] and "[^1]" not in hints[0]
    assert all(value not in hints[0] for value in ("private", "2147483648", "987", "100"))


def test_figure_feedback_limits_verified_markers_in_numeric_order():
    passage = _make_passage(text="Apple revenue was $100 million.")
    answer = _quote(passage, passage.text)
    labels = ["[^10]", "[^6]", "[^5]", "[^4]", "[^3]", "[^2]"]
    answer.citations = [
        answer.citations[0].model_copy(update={"citation_label": label}) for label in labels
    ]
    answer.answer = "Apple revenue was $987 million " + "".join(labels) + "."
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert len(result.correction_hints) == 1
    assert "[^2] [^3] [^4] [^5] [^6]" in result.correction_hints[0]
    assert "[^10]" not in result.correction_hints[0]


@pytest.mark.parametrize("extra", ["", "[^private]", "[^2147483648]"])
def test_causal_feedback_only_names_verified_markers_on_unsupported_claims(extra):
    passage = _make_passage(text="Apple sales rose due to demand.")
    answer = _quote(passage, passage.text)
    answer.citations.append(answer.citations[0].model_copy(update={"citation_label": "[^2]"}))
    answer.answer = (
        "Apple sales rose due to demand [^1].\n"
        f"Apple sales rose due to private factors [^2]{extra}."
    )
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid and result.failure_reason == "cause"
    assert not result.citation_failures
    hints = [hint for hint in result.correction_hints if "causal claims" in hint]
    assert len(hints) == 1
    assert "[^2]" in hints[0] and "[^1]" not in hints[0]
    assert all(value not in hints[0] for value in ("private", "2147483648", "demand"))


def test_causal_feedback_is_bounded_across_claims():
    passage = _make_passage(text="Apple reported sales.")
    answer = _quote(passage, passage.text)
    labels = ["[^10]", "[^6]", "[^5]", "[^4]", "[^3]", "[^2]"]
    answer.citations = [
        answer.citations[0].model_copy(update={"citation_label": label}) for label in labels
    ]
    answer.answer = "\n".join(f"Apple sales rose due to demand {label}." for label in labels)
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert len(result.correction_hints) == 1
    assert "[^2] [^3] [^4] [^5] [^6]" in result.correction_hints[0]
    assert "[^10]" not in result.correction_hints[0]


@pytest.mark.parametrize(("claim", "target"), [
    ("Microsoft reported private revenue.", "claim for MSFT"),
    ("Apple and Microsoft reported private sales.", "claim for AAPL, MSFT"),
    ("Microsoft reported the following revenue:\n- Private sales $987 million.", "list item for MSFT"),
    ("| Private sales | $987 million |", "table row"),
    ("Private revenue grew 12%.", "claim"),
])
def test_uncited_claim_feedback_targets_location_without_copying_text(claim, target):
    passage = _make_passage(text="Apple reported sales.")
    answer = _quote(passage, passage.text)
    answer.answer = f"Apple reported sales [^1].\n{claim}"
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid and result.failure_reason == "inline"
    assert not result.citation_failures
    assert len(result.correction_hints) == 1
    hint = result.correction_hints[0]
    assert f"uncited {target}" in hint
    assert all(value not in hint.lower() for value in ("private", "987", "12%", "[^1]"))


def test_inline_retry_collects_distinct_gaps_after_repeated_claims():
    passage = _make_passage(text="Apple reported sales.")
    answer = _quote(passage, passage.text)
    answer.answer = (
        "Microsoft reported private sales.\n" * 7
        + "Nvidia reported private sales [^1].\nAmazon reported private sales."
    )
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid and result.failure_reason == "inline"
    assert len(result.correction_hints) == 3
    first, second, third = result.correction_hints
    assert "MSFT" in first and "NVDA" in second and "AMZN" in third
    assert "[^1]" in second and "private" not in str(result.correction_hints)
    assert len(result.errors) == 1


def test_inline_retry_caps_distinct_hints_in_encounter_order():
    passage = _make_passage(text="Apple reported sales.")
    answer = _quote(passage, passage.text)
    answer.answer = "Apple reported sales [^1].\n" + "\n".join(
        f"{issuer} reported sales."
        for issuer in ("Microsoft", "Amazon", "Apple", "Google", "Nvidia", "Apple and Amazon")
    )
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert len(result.correction_hints) == 5
    assert "MSFT" in result.correction_hints[0]
    assert "NVDA" in result.correction_hints[-1]


@pytest.mark.parametrize("count", [2, 5, 50])
def test_repeated_source_repairs_preserve_other_guidance_and_counts(count):
    passage = _make_passage()
    answer = _quote(passage, passage.text)
    item = answer.citations[0]
    answer.citations = [
        item.model_copy(update={"citation_label": f"[^{i}]", "ticker": "private"})
        for i in range(1, count + 1)
    ] + [item.model_copy(update={"citation_label": "[^90]", "fiscal_year": 2023})]
    answer.answer = "See " + "".join(c.citation_label for c in answer.citations) + "[^91]."
    result = GroundingValidator().validate(answer, [passage])
    assert not result.is_valid
    assert result.citation_failures == {"issuer_mismatch": count, "filing_year_mismatch": 1}
    assert len(result.invalid_citations) == count + 1
    issuer, year, missing = result.correction_hints
    assert issuer.count("[^") == min(5, count)
    assert "check issuer" in issuer and "private" not in issuer
    assert ("45 more" in issuer) == (count == 50)
    assert "[^90]: check filing year" in year
    assert "[^91]: add a matching citation item" in missing


@pytest.mark.parametrize(("claim", "source_text", "valid"), [
    ("Apple reported purchases from NVIDIA.", "Apple reported purchases from NVIDIA.", True),
    ("Apple reported purchases from NVIDIA Corporation.", "Apple reported purchases from NVIDIA Corporation.", True),
    ("Apple reported contracts with Microsoft Corp.", "Apple reported contracts with Microsoft Corp.", True),
    ("Apple reported agreements with Alphabet, Inc.", "Apple reported agreements with Alphabet, Inc.", True),
    ("Apple reported contracts with Microsoft Corporation and NVIDIA Corporation.",
     "Apple reported contracts with Microsoft Corporation and NVIDIA Corporation.", True),
    ("Apple reported contracts with NVIDIA and Amazon.", "Apple reported contracts with NVIDIA and Amazon.", True),
    ("Apple reported purchases from NVIDIA.", "Apple reported purchases.", False),
    ("Apple and NVIDIA reported purchases.", "Apple and NVIDIA reported purchases.", False),
    ("NVIDIA reported purchases from Apple.", "NVIDIA reported purchases from Apple.", False),
    ("Apple reported purchases from NVIDIA.", "It is false that Apple reported purchases from NVIDIA.", False),
])
def test_partner_claim_requires_full_statement_in_reporting_filing(claim, source_text, valid):
    passage = _make_passage(text=source_text)
    answer = _quote(passage, claim if claim in source_text else source_text)
    answer.answer = f"{claim[:-1]} [^1]."
    result = GroundingValidator().validate(answer, [passage], phase="publication")
    assert result.is_valid is valid


@pytest.mark.parametrize("claim", [
    "Apple reported purchases from NVIDIA, which reported higher revenue.",
    "Apple reported a partnership with NVIDIA, whose sales grew.",
    "Apple reported contracts with NVIDIA and Amazon, which disclosed higher capex.",
    "Apple reported purchases from NVIDIA’s subsidiary.",
    "Apple reported purchases from NVIDIA Corporation’s subsidiary.",
    "Apple reported contracts with Microsoft Corporation, which reported higher sales.",
])
def test_partner_exception_stops_at_ambiguous_or_additional_claims(claim):
    passage = _make_passage(text=claim)
    answer = _quote(passage, claim)
    answer.answer = f"{claim[:-1]} [^1]."
    result = GroundingValidator().validate(answer, [passage], phase="publication")
    assert not result.is_valid
    assert result.failure_reason == "inline"


@pytest.mark.parametrize(("claim", "source_text", "valid"), [
    ("Microsoft Corp. and NVIDIA", "Microsoft Corp. and NVIDIA", True),
    ("Alphabet, Inc. and NVIDIA", "Alphabet, Inc. and NVIDIA", True),
    ("Microsoft Corp., Alphabet Inc., and NVIDIA", "Microsoft Corp., Alphabet Inc., and NVIDIA", True),
    ("Microsoft Corp.", "Microsoft Corp. and NVIDIA", False),
    ("Microsoft Corp.", "Microsoft Corp. Sales rose.", True),
    ("Microsoft Corp.", "Microsoft Corp. were terminated.", False),
    ("Microsoft Corp.", "Microsoft Corp.\nwere terminated.", False),
    ("Alphabet Inc.", "Alphabet Inc. \r\n  had expired.", False),
    ("Microsoft Corp.", "Microsoft Corp.\n\nSales rose.", True),
    ("Microsoft Corp. and NVIDIA", "Microsoft Corp.\nand NVIDIA", True),
    ("Alphabet Inc.", "Alphabet Inc. had expired.", False),
    ("Microsoft Corp.", "Microsoft Corp. only for fiscal 2023.", False),
    ("Alphabet Inc.", "Alphabet Inc. The company reported sales.", True),
])
def test_dotted_partner_names_preserve_statement_boundaries(claim, source_text, valid):
    passage = _make_passage(text=f"Apple reported contracts with {source_text}".rstrip(".") + ".")
    excerpt = f"Apple reported contracts with {claim}".rstrip(".") + "."
    answer = _quote(passage, excerpt)
    answer.answer = f"{excerpt[:-1]} [^1]."
    result = GroundingValidator().validate(answer, [passage], phase="publication")
    assert result.is_valid is valid


@pytest.mark.parametrize("issuer", ["Microsoft Corp.", "Alphabet Inc."])
@pytest.mark.parametrize("matching", [True, False])
@pytest.mark.parametrize("separator", [" ", "\n", " \r\n  "])
def test_abbreviated_issuer_keeps_its_reporting_verb_and_marker(issuer, matching, separator):
    ticker = "MSFT" if issuer.startswith("Microsoft") else "GOOGL"
    if not matching:
        ticker = "AAPL"
    passage = _make_passage(ticker=ticker, text=f"{issuer} reported capex.")
    answer = _quote(passage, passage.text)
    answer.citations[0].ticker = ticker
    answer.answer = f"{issuer}{separator}reported capex [^1]."
    assert GroundingValidator().validate(answer, [passage]).is_valid is matching


def test_suffix_wraps_preserve_paragraphs_and_new_sentences():
    from app.issuers import join_suffix_wraps

    text = "Microsoft Corp.\n\nreported sales\nAlphabet Inc.\r\nSales rose."
    assert join_suffix_wraps(text) == text


@pytest.mark.parametrize("claim", [
    "Microsoft Corp. **reported** capex",
    "Microsoft Corp. *reported* capex",
    "*Microsoft Corp.*\nreported capex",
    "_Microsoft Corp._\n_reported_ capex",
    "__Microsoft Corp.__\r\n  __reported__ capex",
    "Microsoft Corp. _reported_ capex",
    "Microsoft Corp.\n**reported** capex",
    "**Microsoft Corp.**\nreported capex",
    "**Microsoft Corp.**\r\n  **reported** capex",
])
@pytest.mark.parametrize("ticker", ["AAPL", "MSFT"])
def test_emphasized_suffix_continuation_keeps_issuer(claim, ticker):
    passage = _make_passage(ticker=ticker, text="Microsoft Corp. reported capex.")
    answer = _quote(passage, passage.text)
    answer.citations[0].ticker = ticker
    answer.answer = f"{claim} [^1]."
    result = GroundingValidator().validate(answer, [passage])
    assert result.is_valid is (ticker == "MSFT")


@pytest.mark.parametrize("separator", [" ", "\n", "\r\n  "])
@pytest.mark.parametrize("style", ["**", "*", "_", "__"])
def test_emphasized_qualification_cannot_be_cut_after_suffix(separator, style):
    quote = "Apple reported contracts with Microsoft Corp."
    passage = _make_passage(text=quote + separator + f"{style}were terminated{style}.")
    answer = _quote(passage, quote)
    answer.answer = quote[:-1] + " [^1]."
    assert not GroundingValidator().validate(answer, [passage]).is_valid


def test_suffix_wrap_preserves_bold_markers_and_paragraphs():
    from app.issuers import join_suffix_wraps

    text = "**Alphabet Inc.**\n**reported** sales.\n**Microsoft Corp.**\n\n**reported** sales."
    assert join_suffix_wraps(text) == text.replace("**\n**reported", "** **reported")


def test_claim_emphasis_preserves_embedded_underscores():
    from app.issuers import claim_text

    assert claim_text("__Microsoft Corp.__ _reported_ net_sales_fy24") == (
        "Microsoft Corp. reported net_sales_fy24"
    )


@pytest.mark.parametrize(("prefix", "claim", "valid"), [
    ("", "Shipping costs were $89.5 billion and $95.8 billion in 2023 and 2024.", True),
    ("", "Shipping costs were $95.8 billion and $89.5 billion in 2023 and 2024.", False),
    ("", "Shipping costs were $89.5 billion and $95.8 billion in 2022 and 2024.", False),
    ("It is incorrect that ", "Shipping costs were $89.5 billion and $95.8 billion in 2023 and 2024.", False),
])
def test_verbatim_paired_years_require_whole_sentence(prefix, claim, valid):
    from app.assistant.schemas import Claim
    from app.database.chats import visible_message

    quote = "Shipping costs were $89.5 billion and $95.8 billion in 2023 and 2024."
    row = _make_passage(ticker="AMZN", text=f"Other costs declined. {prefix}{quote}")
    answer = GroundedAnswer(
        answer=Claim(text=claim, citation_ids=[1]).render(),
        citations=[CitationItem(
            chunk_id=row.chunk_id, citation_label="[^1]", ticker="AMZN",
            fiscal_year=2024, snippet=quote,
        )],
    )
    result = GroundingValidator().validate(answer, [row], requires_evidence=True)
    assert result.is_valid == valid
    if valid:
        message = {"role": "assistant", "content": answer.answer,
                   "citations": [{"citation_index": 1, "snippet": quote}]}
        assert not visible_message(message)["citations"][0].get("incomplete_excerpt")


@pytest.mark.parametrize(("ending", "prefix", "valid"), [
    (" to offer search services", "", True),
    (" to offer search services", "It is false that ", False),
    (", which reported higher sales", "", False),
    (" to offer services and Google reported higher sales", "", False),
])
def test_licensing_disclosure_requires_complete_reporter_quote(ending, prefix, valid):
    claim = f"We earn revenue from licensing arrangements with Google{ending}."
    passage = _make_passage(text=prefix + claim)
    answer = _quote(passage, claim)
    answer.answer = f"{claim[:-1]} [^1]."
    result = GroundingValidator().validate(answer, [passage], phase="publication")
    assert result.is_valid is valid
