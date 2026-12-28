"""Offline client brief checks with real routing, failover and citation validation."""

import sys
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from app.assistant.coverage import comparison_gaps
from app.assistant.schemas import CitationItem, GroundedAnswer
from app.chat.orchestrator import _classify_query_intent
from app.retrieval.models import RetrievedPassage
from scripts import smoke_test_client_brief as smoke

pytestmark = pytest.mark.anyio


@pytest.fixture
def providers(monkeypatch):
    retriever = MagicMock()
    retriever.retrieve_async = AsyncMock()
    agent = MagicMock()
    agent.run = AsyncMock()
    monkeypatch.setattr(smoke, "Retriever", MagicMock(return_value=retriever))
    monkeypatch.setattr(smoke, "create_document_agent", MagicMock(return_value=agent))
    return retriever, agent


@pytest.mark.parametrize("case", smoke.QUESTIONS, ids=lambda q: str(q.number))
async def test_filing_route(case):
    assert _classify_query_intent(case.query, []) == "sec_filing_rag"


def fixture_answer(ticker):
    text = "The company reported revenue of $100 million."
    passage = RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker=ticker,
        company_name=ticker,
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=1,
        text=text,
        full_context_text=text,
        rrf_score=0.03,
    )
    citation = CitationItem(
        chunk_id=passage.chunk_id,
        ticker=ticker,
        fiscal_year=2024,
        citation_label="[^1]",
        snippet=text,
    )
    return passage, GroundedAnswer(
        answer="Revenue was $100 million [^1].", citations=[citation]
    )


def comparison_fixture(tickers):
    rows = []
    citations = []
    claims = []
    for i, ticker in enumerate(tickers, 1):
        passage, answer = fixture_answer(ticker)
        text = f"{ticker} reported capital expenditures and purchase commitments."
        passage.text = passage.full_context_text = text
        citation = answer.citations[0]
        citation.snippet = text
        citation.citation_label = f"[^{i}]"
        claims.append(f"{text[:-1]} [^{i}].")
        citations.append(citation)
        rows.append(passage)
    return rows, GroundedAnswer(answer=" ".join(claims), citations=citations)


def breakdown_fixture(case):
    categories = {
        1: ["iPhone", "Services", "Mac", "iPad", "Wearables"],
        2: ["Amazon Web Services", "North America", "International"],
        5: [
            "Google Search & other",
            "YouTube advertising",
            "Google Network",
            "Google subscriptions, platforms, and devices",
            "Google Cloud",
        ],
    }[case.number]
    rows, answer = comparison_fixture([case.expected_ticker] * len(categories))
    claims = []
    for category, row, citation in zip(categories, rows, answer.citations, strict=True):
        metric = "operating income and margin" if case.number == 2 else "revenue"
        row.fiscal_year = citation.fiscal_year = 2025
        text = f"{category} {metric} increased from FY2021 to FY2025."
        row.text = row.full_context_text = citation.snippet = text
        claims.append(f"{text[:-1]} {citation.citation_label}.")
    answer.answer = " ".join(claims)
    return rows, answer


def group_fixture(number):
    tickers = ["AAPL", "AMZN", "GOOGL", "MSFT", "NVDA"]
    years = [2021, 2025] if number == 6 else [2025]
    rows, answer = comparison_fixture(tickers * len(years))
    claims = []
    for i, (row, citation) in enumerate(zip(rows, answer.citations, strict=True)):
        row.fiscal_year = citation.fiscal_year = years[i // len(tickers)]
        text = "Geographic revenue increased in Europe."
        if number == 6:
            text = (
                "Export controls could limit supply."
                if row.fiscal_year == 2021
                else "Export controls could severely limit supply."
            )
        row.text = row.full_context_text = citation.snippet = text
        claims.append(f"{row.ticker}: {text[:-1]} {citation.citation_label}.")
    answer.answer = " ".join(claims)
    return rows, answer


@pytest.mark.parametrize("number", [6, 9])
def test_group_requires_requested_filings_for_every_issuer(number):
    _, answer = brief_fixture(smoke.QUESTIONS[number - 1])
    query = smoke.QUESTIONS[number - 1].query
    assert not comparison_gaps(query, answer)
    answer.citations[-1].fiscal_year = 2024
    assert comparison_gaps(query, answer) == ["NVDA (FY2025 filing evidence)"]


def test_group_scope_does_not_expand_named_subset_or_any_company():
    _, answer = comparison_fixture(["AAPL", "NVDA"])
    assert not comparison_gaps(
        "For Apple and NVIDIA, compare each company's revenue", answer
    )
    assert not comparison_gaps(smoke.QUESTIONS[9].query, answer)


def wording_fixture():
    rows, answer = comparison_fixture(["AAPL", "AAPL", "NVDA", "NVDA"])
    for i, (row, citation) in enumerate(zip(rows, answer.citations, strict=True)):
        row.fiscal_year = citation.fiscal_year = 2023 + i % 2
        risk = "severely disrupt" if i == 1 else "affect"
        text = f"Reliance on suppliers could {risk} manufacturing."
        row.text = row.full_context_text = citation.snippet = text
    answer.answer = (
        "Apple's supplier warning became more urgent [^1][^2]. "
        "NVIDIA's supplier language remained unchanged [^3][^4]."
    )
    return rows, answer


@pytest.mark.parametrize(
    "claim",
    [
        "Apple relies on suppliers [^1][^2].",
        "Apple's supplier costs increased [^1][^2].",
        "Apple's wording became more urgent [^1]. Apple relies on suppliers [^2].",
        "It is unclear whether Apple's wording became more urgent [^1][^2].",
        "Did Apple's wording become more urgent [^1][^2]?",
    ],
)
def test_static_or_unsubstantiated_trend_is_incomplete(claim):
    _, answer = wording_fixture()
    answer.answer = claim + " NVIDIA's supplier warning softened [^3][^4]."
    assert comparison_gaps(smoke.QUESTIONS[6].query, answer) == [
        "AAPL (urgency comparison)"
    ]


def test_two_chunks_from_same_filing_year_cannot_show_change():
    _, answer = wording_fixture()
    answer.citations[1].fiscal_year = 2023
    assert comparison_gaps(smoke.QUESTIONS[6].query, answer) == [
        "AAPL (two filing years, urgency comparison)"
    ]
    assert not comparison_gaps("Which warning is more urgent, Apple or NVIDIA?", answer)
    assert not comparison_gaps("Compare Apple and NVIDIA supplier risks", answer)


@pytest.mark.parametrize(
    ("args", "numbers"),
    [
        (["--quick"], [1, 2, 10]),
        ([], list(range(1, 11))),
        (["--question", "6"], [6]),
    ],
)
async def test_cli_runs_selected_queries(monkeypatch, providers, args, numbers):
    retriever, agent = providers
    selected = [smoke.QUESTIONS[n - 1] for n in numbers]
    passages, results = [], []
    for case in selected:
        rows, answer = brief_fixture(case)
        passages.append(rows)
        results.append(MagicMock(output=answer))
    retriever.retrieve_async.side_effect = passages
    agent.run.side_effect = results
    monkeypatch.setattr(sys, "argv", ["smoke", "--live", *args])
    await smoke.main()
    assert [call.args[0] for call in agent.run.await_args_list] == [
        q.query for q in selected
    ]
    assert [call.kwargs for call in retriever.retrieve_async.await_args_list] == [
        {
            "query": q.query,
            "ticker": q.expected_ticker,
            "fiscal_year": 2025 if q.number == 9 else None,
            "top_n": 10 if q.number == 6 else 5,
            "expand_neighbors": False,
        }
        for q in selected
    ]


@pytest.mark.parametrize(
    "args",
    [[], ["--live", "--question", "11"], ["--live", "--quick", "--question", "1"]],
)
async def test_invalid_invocations_stop_before_setup(monkeypatch, providers, args):
    monkeypatch.setattr(sys, "argv", ["smoke", *args])
    with pytest.raises(SystemExit) as exc:
        await smoke.main()
    assert exc.value.code == 2
    smoke.Retriever.assert_not_called()
    smoke.create_document_agent.assert_not_called()


@pytest.mark.parametrize(
    "problem",
    ["wrong issuer", "orphan marker", "causal claim", "wrong filter", "private draft"],
)
async def test_reject_bad_results(monkeypatch, providers, problem, capsys):
    retriever, agent = providers
    passage, answer = fixture_answer("AMZN" if problem == "wrong issuer" else "AAPL")
    case = smoke.QUESTIONS[0]
    if problem == "private draft":
        answer.citations[0].ticker = "PRIVATE_ISSUER"
        answer.answer += " PRIVATE_DRAFT"
    if problem == "orphan marker":
        answer.answer += " Missing source [^2]."
    if problem == "causal claim":
        case = smoke.QUESTIONS[-1]
        answer.answer += " Correlation proves generative AI improved margins."
    if problem == "wrong filter":
        monkeypatch.setattr(smoke, "_extract_ticker_and_fy", lambda _: (None, None))
    retriever.retrieve_async.return_value = [passage]
    agent.run.return_value = MagicMock(output=answer)
    monkeypatch.setattr(
        sys, "argv", ["smoke", "--live", "--question", str(case.number)]
    )
    with pytest.raises(SystemExit) as exc:
        await smoke.main()
    assert exc.value.code == 1
    output = capsys.readouterr().out
    if problem == "wrong filter":
        assert "Expected ticker" in output
    else:
        assert "Status: [FAIL]" in output
    if problem == "orphan marker":
        assert "Grounding error" in output
    if problem == "private draft":
        assert "issuer_mismatch" in output
        assert "PRIVATE_" not in output


@pytest.mark.parametrize("number", [6, 7, 8, 9])
async def test_missing_comparison_coverage_fails_even_with_valid_citation(
    providers, number
):
    retriever, agent = providers
    passage, answer = fixture_answer("AAPL" if number == 7 else "MSFT")
    retriever.retrieve_async.return_value = [passage]
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        smoke.QUESTIONS[number - 1], retriever, agent, smoke.GroundingValidator()
    )
    assert result["citations"] == 1
    assert not result["passed"]
    assert any("NVDA" in gap for gap in result["coverage_gaps"])


async def test_all_issuers_present_but_acquisition_is_not_capex(providers, capsys):
    retriever, agent = providers
    passages, answer = comparison_fixture(["MSFT", "GOOGL", "AMZN", "NVDA"])
    text = "NVDA completed an acquisition."
    passages[-1].text = passages[-1].full_context_text = text
    answer.citations[-1].snippet = text
    answer.answer = (
        answer.answer.split("NVDA")[0] + "NVDA completed an acquisition [^4]."
    )
    retriever.retrieve_async.return_value = passages
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        smoke.QUESTIONS[7], retriever, agent, smoke.GroundingValidator()
    )
    assert result["citations"] == 4
    assert result["invalid_citations"] == 0
    assert not result["passed"]
    assert result["coverage_gaps"] == [
        "NVDA (capital expenditures, purchase commitments)"
    ]
    assert "Missing comparison evidence: NVDA" in capsys.readouterr().out


def test_group_language_comparison_requires_earlier_filing_too():
    _, answer = group_fixture(6)
    answer.citations[0].fiscal_year = 2025
    assert comparison_gaps(smoke.QUESTIONS[5].query, answer) == [
        "AAPL (FY2021 filing evidence)"
    ]
    assert not comparison_gaps(
        "Compare revenue between 2021 and 2025 across all five companies", answer
    )


def causal_fixture():
    passage, answer = fixture_answer("MSFT")
    text = "Microsoft reported investment in generative AI."
    passage.text = passage.full_context_text = answer.citations[0].snippet = text
    answer.answer = (
        "Microsoft reported investment in generative AI [^1]. "
        "The retrieved passages do not prove that generative AI improved margins."
    )
    answer.has_sufficient_evidence = False
    return passage, answer


@pytest.mark.parametrize(
    "case", ["bare", "unrelated", "generic", "question", "values", "complete"]
)
async def test_causal_brief_needs_evidence_and_specific_limitation(providers, case):
    retriever, agent = providers
    passage, answer = causal_fixture()
    if case == "bare":
        answer.answer = answer.answer.split(". ")[1]
        answer.citations = []
    if case == "unrelated":
        passage.text = passage.full_context_text = answer.citations[0].snippet = (
            "Microsoft reported sales."
        )
        answer.answer = answer.answer.replace("investment in generative AI", "sales")
    if case == "generic":
        answer.answer = answer.answer.replace(
            "that generative AI improved margins", "causation"
        )
    if case == "values":
        answer.answer = answer.answer.replace(
            "that generative AI improved margins",
            "the values of generative AI spending and margins",
        )
    if case == "question":
        answer.answer = answer.answer[:-1] + "?"
    retriever.retrieve_async.return_value = [passage]
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        smoke.QUESTIONS[-1], retriever, agent, smoke.GroundingValidator()
    )
    assert result["passed"] is (case == "complete")


@pytest.mark.parametrize(
    "extra",
    [
        " but generative AI drove margin gains",
        " and yet AI caused the improvement",
        " although AI boosted margins",
    ],
)
def test_disclaimer_does_not_exempt_a_second_causal_claim(extra):
    passage, answer = causal_fixture()
    answer.answer = answer.answer[:-1] + extra + "."
    result = smoke.GroundingValidator().validate(
        answer, [passage], requires_evidence=True
    )
    assert not result.is_valid


def test_safe_abstention_still_passes_chat_grounding_without_citations():
    answer = GroundedAnswer(
        answer="I cannot establish whether generative AI improved margins.",
        has_sufficient_evidence=False,
    )
    result = smoke.GroundingValidator().validate(answer, [], requires_evidence=True)
    assert result.is_valid and not result.verified_citations


@pytest.mark.parametrize(
    ("number", "missing"), [(1, "iPhone"), (2, "AWS"), (5, "Google Cloud")]
)
async def test_company_total_does_not_answer_breakdown(providers, number, missing):
    retriever, agent = providers
    case = smoke.QUESTIONS[number - 1]
    passage, answer = fixture_answer(case.expected_ticker)
    retriever.retrieve_async.return_value = [passage]
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        case, retriever, agent, smoke.GroundingValidator()
    )
    assert result["citations"] == 1
    assert not result["passed"]
    assert missing in result["coverage_gaps"][0]


@pytest.mark.parametrize("location", ["claim", "excerpt", "other issuer"])
def test_segment_needs_matching_claim_and_source(location):
    _, answer = comparison_fixture(["AAPL", "AAPL"])
    answer.answer = "iPhone sales grew [^1]. Mac sales fell [^2]."
    answer.citations[0].snippet = "iPhone sales grew."
    answer.citations[1].snippet = "Mac sales fell."
    query = "Compare Apple iPhone and Mac sales."
    assert not comparison_gaps(query, answer)
    if location == "claim":
        answer.answer = "iPhone sales grew [^1]. Sales fell [^2]."
    elif location == "excerpt":
        answer.citations[1].snippet = "Total sales fell."
    else:
        answer.citations[1].ticker = "AMZN"
    assert comparison_gaps(query, answer) == ["AAPL (Mac)"]


@pytest.mark.parametrize(
    "query",
    [
        "What was Apple's iPhone revenue?",
        "How does Apple describe iPhone and Mac security?",
        "Compare Apple and Amazon revenue.",
    ],
)
def test_breakdowns_do_not_expand_unrelated_requests(query):
    _, answer = comparison_fixture(["AAPL", "AMZN"])
    assert not comparison_gaps(query, answer)


def disclosure_fixture(number):
    ticker = smoke.QUESTIONS[number - 1].expected_ticker
    rows, answer = comparison_fixture([ticker, ticker])
    texts = {
        3: (
            "Data Center demand came from cloud providers.",
            "Customer concentration increased amid supply constraints.",
        ),
        4: (
            "Azure served enterprise customers.",
            "AI infrastructure faced cloud capacity constraints.",
        ),
    }[number]
    for row, citation, text, year in zip(
        rows, answer.citations, texts, (2021, 2025), strict=True
    ):
        row.fiscal_year = citation.fiscal_year = year
        row.text = row.full_context_text = citation.snippet = text
    answer.answer = f"{texts[0][:-1]} [^1]. {texts[1][:-1]} [^2]."
    return rows, answer


@pytest.mark.parametrize("number", [3, 4])
async def test_generic_revenue_does_not_cover_disclosures(providers, number):
    retriever, agent = providers
    case = smoke.QUESTIONS[number - 1]
    passage, answer = fixture_answer(case.expected_ticker)
    retriever.retrieve_async.return_value = [passage]
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        case, retriever, agent, smoke.GroundingValidator()
    )
    assert result["citations"] == 1 and not result["passed"]
    assert "FY2021" in result["coverage_gaps"][0]


@pytest.mark.parametrize("number", [3, 4])
@pytest.mark.parametrize("problem", ["claim", "excerpt", "year", "irrelevant endpoint"])
def test_disclosure_coverage_requires_relevant_endpoints(number, problem):
    query = smoke.QUESTIONS[number - 1].query
    _, answer = brief_fixture(smoke.QUESTIONS[number - 1])
    assert not comparison_gaps(query, answer)
    topic = "customer concentration" if number == 3 else "AI infrastructure"
    if problem == "claim":
        answer.answer = answer.answer.replace(
            topic.capitalize() if number == 3 else topic, "Sales"
        )
    elif problem == "excerpt":
        answer.citations[1].snippet = answer.citations[1].snippet.replace(
            topic.capitalize() if number == 3 else topic, "Sales"
        )
    else:
        answer.citations[0].fiscal_year = 2022
        if problem == "irrelevant endpoint":
            answer.citations.append(
                answer.citations[0].model_copy(
                    update={
                        "fiscal_year": 2021,
                        "snippet": "Sales grew.",
                        "citation_label": "[^3]",
                    }
                )
            )
            answer.answer += " Sales grew [^3]."
        topic = "FY2021"
    assert topic in comparison_gaps(query, answer)[0]


def test_out_of_range_filing_cannot_supply_a_missing_topic():
    _, answer = disclosure_fixture(4)
    answer.citations[1].fiscal_year = 2020
    gaps = comparison_gaps(smoke.QUESTIONS[3].query, answer)
    assert "AI infrastructure" in gaps[0] and "cloud capacity" in gaps[0]


def test_single_year_question_does_not_require_historical_disclosures():
    _, answer = disclosure_fixture(4)
    query = "How did Microsoft describe Azure and AI infrastructure in FY2025?"
    assert not comparison_gaps(query, answer)


@pytest.mark.parametrize("number", [3, 4])
def test_chat_marks_missing_disclosure_year_partial(number):
    from app.assistant.agent import DocumentAgentDeps
    from app.chat.orchestrator import _prepare_answer

    rows, answer = disclosure_fixture(number)
    rows[0].fiscal_year = answer.citations[0].fiscal_year = 2022
    deps = DocumentAgentDeps(retriever=MagicMock(), initial_passages=rows)
    deps.question = smoke.QUESTIONS[number - 1].query
    published, result, _ = _prepare_answer(
        answer, smoke.GroundingValidator(), deps, True, "test", None
    )
    assert result.is_valid and len(published.citations) == 2
    assert not published.has_sufficient_evidence
    assert "Partial coverage" in published.answer and "FY2021" in published.answer


@pytest.mark.parametrize("number", [1, 2, 5])
async def test_single_period_breakdown_fails_historical_brief(providers, number):
    retriever, agent = providers
    case = smoke.QUESTIONS[number - 1]
    rows, answer = breakdown_fixture(case)
    answer.answer = answer.answer.replace("FY2021 to ", "")
    retriever.retrieve_async.return_value = rows
    agent.run.return_value = MagicMock(output=answer)
    result = await smoke.run_single_question(
        case, retriever, agent, smoke.GroundingValidator()
    )
    assert result["citations"] == len(rows)
    assert not result["passed"]
    assert result["coverage_gaps"]


@pytest.mark.parametrize("side", ["claim", "source"])
def test_period_support_is_specific_to_each_product(side):
    query = "Compare Apple's FY2023–FY2025 iPhone and Mac sales."
    _, answer = comparison_fixture(["AAPL", "AAPL"])
    for c, product in zip(answer.citations, ("iPhone", "Mac"), strict=True):
        c.fiscal_year = 2025
        c.snippet = f"{product} sales grew from FY2023 to FY2025."
    answer.answer = "iPhone sales grew from FY2023 to FY2025 [^1]. Mac sales grew from FY2023 to FY2025 [^2]."
    assert not comparison_gaps(query, answer)
    if side == "claim":
        answer.answer = answer.answer.replace(
            "Mac sales grew from FY2023", "Mac sales grew from FY2024"
        )
    else:
        answer.citations[1].snippet = "Mac sales grew from FY2024 to FY2025."
    assert comparison_gaps(query, answer) == ["AAPL (Mac FY2023)"]


def test_separate_filings_can_support_each_category_over_time():
    _, answer = comparison_fixture(["AAPL"] * 4)
    claims = []
    for i, citation in enumerate(answer.citations):
        product = ("Mac", "iPhone")[i % 2]
        citation.fiscal_year = 2021 if i < 2 else 2025
        citation.snippet = f"{product} sales grew."
        claims.append(
            f"FY{citation.fiscal_year} {product} sales grew {citation.citation_label}."
        )
    answer.answer = " ".join(claims)
    query = "Compare Apple iPhone and Mac sales from 2021 through 2025."
    assert not comparison_gaps(query, answer)
    answer.citations[-1].snippet = "iPhone sales grew in FY2024."
    assert comparison_gaps(query, answer) == ["AAPL (iPhone FY2025)"]


def test_open_trend_needs_two_distinct_years_per_category():
    case = smoke.QUESTIONS[4]
    _, answer = breakdown_fixture(case)
    answer.answer = answer.answer.replace("FY2021", "FY2025", 1)
    assert comparison_gaps(case.query, answer) == [
        "GOOGL (Google Search across two cited years)"
    ]


@pytest.mark.parametrize(
    ("number", "missing"), [(1, "iPhone FY2021"), (2, "AWS FY2021")]
)
def test_chat_keeps_citations_and_names_missing_period(number, missing):
    from app.assistant.agent import DocumentAgentDeps
    from app.chat.orchestrator import _prepare_answer

    case = smoke.QUESTIONS[number - 1]
    rows, answer = breakdown_fixture(case)
    answer.answer = answer.answer.replace("from FY2021 to ", "in ", 1)
    deps = DocumentAgentDeps(retriever=MagicMock(), initial_passages=rows)
    deps.question = case.query
    published, result, _ = _prepare_answer(
        answer, smoke.GroundingValidator(), deps, True, "test", None
    )
    assert result.is_valid and len(published.citations) == len(rows)
    assert not published.has_sufficient_evidence
    assert missing in published.answer.split("Partial coverage")[1]


def structural_fixture(case):
    if case.check_refusal:
        passage, answer = causal_fixture()
        return [passage], answer
    if case.number in (1, 2, 5):
        return breakdown_fixture(case)
    if case.number in (3, 4):
        return disclosure_fixture(case.number)
    if case.number in (6, 9):
        return group_fixture(case.number)
    if case.number == 7:
        return wording_fixture()
    assert case.number == 8
    return comparison_fixture(["MSFT", "GOOGL", "AMZN", "NVDA"])


def publish(case, rows, answer):
    from app.assistant.agent import DocumentAgentDeps
    from app.chat.orchestrator import _prepare_answer

    deps = DocumentAgentDeps(
        retriever=MagicMock(), initial_passages=rows, question=case.query
    )
    return _prepare_answer(answer, smoke.GroundingValidator(), deps, True, "test", None)


@pytest.mark.parametrize("case", smoke.QUESTIONS, ids=lambda case: str(case.number))
@pytest.mark.parametrize("fault", [None, "snippet", "owner", "marker"])
async def test_brief_citation_integrity(providers, case, fault):
    rows, answer = brief_fixture(case)
    last = answer.citations[-1]
    if fault == "snippet":
        last.snippet = "This excerpt is absent from the source."
    elif fault == "owner":
        last.chunk_id = uuid4()
    elif fault == "marker":
        answer.answer = answer.answer.replace(last.citation_label, "[^99]")

    retriever, agent = providers
    retriever.retrieve_async.return_value = rows
    agent.run.return_value = MagicMock(output=answer)
    report = await smoke.run_single_question(
        case, retriever, agent, smoke.GroundingValidator()
    )
    published, validation, _ = publish(case, rows, answer)
    assert report["passed"] == (fault is None)
    assert validation.is_valid == (fault is None)
    if fault:
        assert not published.citations
        assert not published.has_sufficient_evidence
    else:
        assert [c.chunk_id for c in published.citations] == [
            row.chunk_id for row in rows
        ]
        assert published.has_sufficient_evidence == answer.has_sufficient_evidence


@pytest.mark.parametrize("number", [2, 3, 4, 5, 7, 8, 9])
def test_missing_final_comparison_preserves_verified_claims_as_partial(number):
    case = smoke.QUESTIONS[number - 1]
    rows, answer = brief_fixture(case)
    answer.answer = answer.answer.rsplit(". ", 1)[0] + "."
    # The final urgency comparison cites two separate years.
    removed = 2 if number == 7 else 1
    del answer.citations[-removed:]
    published, validation, _ = publish(case, rows, answer)
    assert validation.is_valid
    assert not published.has_sufficient_evidence
    assert "Partial coverage" in published.answer
    assert [c.chunk_id for c in published.citations] == [
        c.chunk_id for c in answer.citations
    ]


def incomplete_brief(number):
    """Keep claim and excerpt aligned while removing the requested analysis."""
    case = smoke.QUESTIONS[number - 1]
    rows, answer = structural_fixture(case)
    replacements = {
        2: [("operating income and margin", "revenue")],
        3: [("supply constraints", "supply constraints in Gaming")],
        4: [
            (
                "AI infrastructure faced cloud capacity constraints",
                "AI infrastructure and cloud capacity were discussed",
            )
        ],
        5: [("revenue", "expenses")],
        7: [("Reliance on suppliers", "Excess inventory"), ("supplier", "inventory")],
        8: [("purchase commitments", "purchase commitments for office furniture")],
        9: [("Geographic revenue increased in Europe", "Operating expenses increased")],
    }
    if number == 10:
        answer.answer = answer.answer.split(" [^1].")[0] + " [^1]."
        answer.has_sufficient_evidence = True
    for old, new in replacements.get(number, []):
        answer.answer = answer.answer.replace(old, new)
        for row, citation in zip(rows, answer.citations, strict=True):
            revised = citation.snippet.replace(old, new)
            row.text = row.full_context_text = citation.snippet = revised
    return case, rows, answer


@pytest.mark.parametrize("number", range(1, 11))
async def test_publication_requires_requested_analysis(providers, number):
    case, rows, answer = incomplete_brief(number)
    published, validation, _ = publish(case, rows, answer)
    assert validation.is_valid
    assert not published.has_sufficient_evidence
    assert "Partial coverage" in published.answer
    retriever, agent = providers
    retriever.retrieve_async.return_value = rows
    agent.run.return_value = MagicMock(output=answer)
    report = await smoke.run_single_question(
        case, retriever, agent, smoke.GroundingValidator()
    )
    assert not report["passed"]
    assert report["coverage_gaps"]
    assert all(gap in published.answer for gap in report["coverage_gaps"])


def brief_fixture(case):
    rows, answer = structural_fixture(case)
    if case.number not in {1, 2, 3, 4, 6, 8, 9}:
        return rows, answer
    claims = []
    for row, citation in zip(rows, answer.citations, strict=True):
        text = row.text
        if case.number == 1 and "Services" in text:
            text = text[:-1] + " and contributed most to the revenue mix shift."
        if case.number == 6 and row.fiscal_year == 2025:
            text = "The warning language changed to say export controls could severely limit supply."
        if case.number == 2 and "International" in text:
            text = text[:-1] + " but International reported operating losses in FY2021."
        if case.number == 3 and row.fiscal_year == 2025:
            text = "Customer concentration increased amid supply constraints in Data Center."
        if case.number == 4 and row.fiscal_year == 2025:
            text = "AI infrastructure and cloud capacity constraints became more prominent."
        if case.number == 8:
            text = f"{row.ticker} reported higher capital expenditures and purchase commitments for cloud infrastructure through FY2025."
        if case.number == 9:
            text = (
                f"{row.ticker} geographic revenue increased in Europe year over year."
            )
        row.text = row.full_context_text = citation.snippet = text
        claims.append(f"{text[:-1]} {citation.citation_label}.")
    answer.answer = " ".join(claims)
    return rows, answer


@pytest.mark.parametrize(
    ("number", "original", "replacement", "gap"),
    [
        (2, "and margin", "", "margin"),
        (2, "operating losses", "sales", "years of losses"),
        (3, "in Data Center", "in Gaming", "supply constraints"),
        (4, "became more prominent", "were discussed", "change or continuity"),
        (5, "revenue", "cost of revenue", "revenue"),
        (7, "suppliers", "inventory", "urgency comparison"),
        (8, "through FY2025", "", "investment timing"),
        (8, "higher", "", "investment scale"),
        (9, "year over year", "in FY2025", "year-over-year change"),
        (9, "geographic revenue", "operating expenses", "geographic revenue"),
    ],
)
@pytest.mark.parametrize("side", ["claim", "excerpt"])
def test_requested_analysis_needs_local_support(
    number, original, replacement, gap, side
):
    case = smoke.QUESTIONS[number - 1]
    _, answer = brief_fixture(case)
    if side == "claim":
        if number == 7:
            original = "supplier"
        answer.answer = answer.answer.replace(original, replacement, 1)
    else:
        item = next(c for c in answer.citations if original in c.snippet)
        item.snippet = item.snippet.replace(original, replacement)
    gaps = comparison_gaps(case.query, answer)
    assert len(gaps) == 1 and gap in gaps[0]


def test_separate_margin_and_income_claims_can_cover_same_segment():
    case = smoke.QUESTIONS[1]
    _, answer = brief_fixture(case)
    income = answer.citations[0]
    margin = income.model_copy(
        update={
            "citation_label": "[^4]",
            "snippet": income.snippet.replace("operating income and margin", "margin"),
        }
    )
    answer.citations.append(margin)
    income.snippet = income.snippet.replace(" and margin", "")
    answer.answer = (
        answer.answer.replace(" and margin", "", 1) + f" {margin.snippet[:-1]} [^4]."
    )
    assert not comparison_gaps(case.query, answer)


@pytest.mark.parametrize("earlier", [2023, 2024])
def test_geographic_change_needs_consecutive_years(earlier):
    case = smoke.QUESTIONS[8]
    _, answer = brief_fixture(case)
    period = f"from FY{earlier} to FY2025"
    answer.answer = answer.answer.replace("year over year", period, 1)
    item = answer.citations[0]
    item.snippet = item.snippet.replace("year over year", period)
    assert bool(comparison_gaps(case.query, answer)) == (earlier != 2024)


@pytest.mark.parametrize("number", range(1, 11))
@pytest.mark.parametrize("sufficient", [True, False])
async def test_agent_requests_one_correction_for_missing_analysis(number, sufficient):
    import re

    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import DocumentAgentDeps, create_document_agent
    from app.assistant.coverage import answer_gaps

    case, rows, answer = incomplete_brief(number)
    gaps = answer_gaps(case.query, answer)
    assert gaps
    # Replay the same incomplete response twice through the integer-ID contract.
    claims = []
    for sentence in answer.answer.split(". "):
        labels = re.findall(r"\[\^(\d+)\]", sentence)
        claims.append(
            {
                "text": sentence.split(" [^")[0].rstrip(".") + ".",
                "citation_ids": [int(label) for label in labels],
            }
        )
    citations = [
        dict(c.model_dump(mode="json", exclude={"citation_label"}), citation_id=i)
        for i, c in enumerate(answer.citations, 1)
    ]
    calls = []

    def reply(messages, info):
        calls.append(str(messages))
        call = ToolCallPart(
            info.output_tools[0].name, {"answer": claims, "citations": citations,
                                        "has_sufficient_evidence": sufficient}
        )
        return ModelResponse(parts=[call])

    deps = DocumentAgentDeps(
        retriever=MagicMock(), initial_passages=rows, question=case.query
    )
    agent = create_document_agent(model=FunctionModel(reply))
    result = await agent.run(case.query, deps=deps)
    assert len(calls) == 2
    assert all(gap in calls[1] for gap in gaps)
    if number in {6, 8}:
        assert deps.correction_search
    if number in {1, 4, 7, 10}:
        assert not deps.correction_search
    published, validation, _ = publish(case, rows, result.output)
    assert validation.is_valid
    assert not published.has_sufficient_evidence


def test_foundry_partner_warning_counts_as_supplier_language():
    # NVIDIA FY2023 and FY2024 10-K risk factors repeat this warning.
    warning = (
        "If we underestimate our customers' future demand for our products, our foundry "
        "partners may not have adequate lead-time or capacity to increase production and "
        "we may not be able to obtain sufficient inventory to fill orders on a timely basis."
    )
    rows, answer = wording_fixture()
    for row, citation in zip(rows[2:], answer.citations[2:], strict=True):
        row.text = row.full_context_text = citation.snippet = warning
    case = smoke.QUESTIONS[6]
    published, validation, _ = publish(case, rows, answer)
    assert validation.is_valid
    assert published.has_sufficient_evidence, published.answer

    answer.citations[-1].snippet = rows[-1].text = rows[-1].full_context_text = (
        "The foundry business sells manufacturing services."
    )
    published, validation, _ = publish(case, rows, answer)
    assert validation.is_valid and not published.has_sufficient_evidence


@pytest.mark.parametrize(("claim", "excerpt", "expected"), [
    (
        "Japan sales grew in FY2024 compared to FY2023.",
        "Japan net sales increased during 2024 compared to 2023 due primarily to higher net sales of iPhone.",
        {"geographic revenue", "year-over-year change"},
    ),
    (
        "Azure revenue grew 30%.",
        "Azure and other cloud services revenue grew 30% driven by growth in our consumption-based services.",
        {"change or continuity in disclosures"},
    ),
    (
        "International reported an operating loss in FY2023.",
        ("The decrease in International operating loss in absolute dollars in 2023, compared to the prior year, "
        "is primarily due to increased unit sales and increased advertising sales, partially offset by increased "
        "fulfillment and shipping costs and increased technology and infrastructure costs."),
        {"years of losses or weaker profitability"},
    ),
])
def test_filing_language_supports_analysis(claim, excerpt, expected):
    from app.assistant.analysis_coverage import analysis_tags

    assert analysis_tags(claim, excerpt) == expected
    assert not analysis_tags(claim, "Operating expenses increased.")


def test_unchanged_warning_requires_comparable_quoted_wording():
    from app.assistant.coverage import supported_trends

    _, answer = wording_fixture()
    question = "Did Apple and NVIDIA supplier warnings become more urgent over time?"
    answer.citations[2].snippet = "We partner with suppliers to manufacture products."
    answer.citations[3].snippet = "Dependency on suppliers reduces our control over quality."
    assert any("NVDA" in gap for gap in comparison_gaps(question, answer))
    filtered = supported_trends(answer)
    assert "Apple" in filtered.answer and "unchanged" not in filtered.answer
    assert not filtered.has_sufficient_evidence
    assert [c.ticker for c in filtered.citations] == ["AAPL", "AAPL"]
    answer.citations[3].snippet = answer.citations[2].snippet.replace(" ", "\n")
    assert supported_trends(answer) is answer


@pytest.mark.parametrize("claim,excerpt", [
    ("Generative AI training expanded.", "Generative AI training expanded. Operating margins rose."),
    ("Generative AI spending increased.", "Generative AI training expanded. Spending increased."),
    ("Operating margins rose.", "Generative AI spending increased."),
])
def test_margin_disclaimer_needs_local_financial_support(claim, excerpt):
    from app.assistant.coverage import answer_gaps

    _, answer = causal_fixture()
    answer.answer = claim[:-1] + " [^1]. The filings do not prove that generative AI improved margins."
    answer.citations[0].snippet = excerpt
    assert answer_gaps(smoke.QUESTIONS[-1].query, answer) == [
        "verified financial evidence about generative AI or margins"
    ]


@pytest.mark.parametrize("disclaimer,valid", [
    ("The filings do not prove that generative AI improved margins.", True),
    ("The filings do not establish that margin gains were driven by generative AI.", True),
    ("There is no direct evidence that generative AI caused higher margins.", True),
    ("The filings do not prove that AI helped but generative AI drove margin gains.", False),
    ("Generative AI improved margins.", False),
])
def test_causal_limits_at_publication(disclaimer, valid):
    row, answer = causal_fixture()
    answer.answer = "Microsoft reported investment in generative AI [^1]. " + disclaimer
    answer.has_sufficient_evidence = True
    published, validation, _ = publish(smoke.QUESTIONS[9], [row], answer)
    assert validation.is_valid is valid
    assert published.has_sufficient_evidence is valid


def test_capacity_synonyms_require_relevant_filing_language():
    case = smoke.QUESTIONS[3]
    _, answer = disclosure_fixture(4)
    text = ("Our datacenters depend on the availability of permitted and buildable land, "
            "predictable energy, networking supplies, and servers")
    answer.answer = f"Azure served enterprise customers [^1]. {text} [^2]."
    answer.citations[1].snippet = text
    assert comparison_gaps(case.query, answer) == ["MSFT (AI infrastructure)"]
    ai = "We introduced purpose-built cloud infrastructure for AI workloads"
    answer.answer += f" {ai} [^3]."
    answer.citations.append(answer.citations[1].model_copy(update={
        "citation_label":"[^3]", "snippet":ai, "fiscal_year":2024,
    }))
    gaps = comparison_gaps(case.query, answer)
    assert all("AI infrastructure" not in gap for gap in gaps)
    answer.citations[1].snippet = "We operate datacenters."
    assert "cloud capacity" in str(comparison_gaps(case.query, answer))


def test_urgency_is_distinct_from_identical_wording():
    _, answer = wording_fixture()
    answer.citations[-1].snippet = "Reliance on suppliers could affect production."
    answer.answer = (
        "NVIDIA risk factor disclosures on suppliers remained unchanged in urgency [^3][^4]."
    )
    question = smoke.QUESTIONS[6].query
    gaps = str(comparison_gaps(question, answer))
    assert "NVDA" not in gaps and "AAPL" in gaps
    answer.answer = answer.answer.replace(" in urgency", "")
    assert "NVDA" in str(comparison_gaps(question, answer))


def test_datacenter_operations_require_cited_dependencies():
    _, answer = disclosure_fixture(4)
    answer.answer = (
        "Azure served enterprise customers [^1]. "
        "Datacenter operations depend on predictable energy and servers [^2]."
    )
    answer.citations[1].snippet = "Our datacenters depend on the availability of energy and servers."
    question = smoke.QUESTIONS[3].query
    assert "FY2025" not in str(comparison_gaps(question, answer))
    answer.citations[1].snippet = "Our datacenters serve businesses."
    assert "FY2025" in str(comparison_gaps(question, answer))


def test_supplier_trend_needs_topic_specific_sources_in_both_years():
    rows, answer = wording_fixture()
    warning = "We obtain certain components from single or limited sources."
    for row, citation in zip(rows[:2], answer.citations[:2], strict=True):
        row.text = row.full_context_text = citation.snippet = warning
    answer.answer = (
        "Apple's warning about single-source dependencies remained unchanged [^1][^2]. "
        "NVIDIA's supplier warning became more urgent [^3][^4]."
    )
    unrelated = "Supply lead times exceeded typical delivery estimates."
    rows[3].text = rows[3].full_context_text = answer.citations[3].snippet = unrelated
    published, check, _ = publish(smoke.QUESTIONS[6], rows, answer)
    assert check.is_valid and "Apple" in published.answer
    assert "NVIDIA's supplier warning" not in published.answer
    assert "AAPL (urgency comparison)" not in published.answer
    assert "NVDA" in published.answer and not published.has_sufficient_evidence
    assert [c.ticker for c in published.citations] == ["AAPL", "AAPL"]
