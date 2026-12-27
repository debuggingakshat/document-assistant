"""Exercise the actual starter cards through the same planner as chat."""

import json
import re
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.assistant.agent import DocumentAgentDeps, _resolve_draft
from app.assistant.schemas import AnswerDraft, Claim, DraftCitation
from app.chat.orchestrator import _prepare_answer, plan_retrieval
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage

_CHAT = (
    Path(__file__).resolve().parents[3] / "frontend/src/components/chat/ChatArea.tsx"
)


_CASES = json.loads(Path(__file__).with_name("starter_excerpts.json").read_text())


def test_starter_inventory():
    cards = (
        _CHAT.read_text()
        .split("const ALL_STARTER_PROMPTS = [", 1)[1]
        .split("\n]", 1)[0]
    )
    questions = [
        json.loads(q)
        for q in re.findall(r'^\s*question: (".*"),$', cards, re.MULTILINE)
    ]
    assert len(questions) == 36
    assert sorted(questions) == sorted(case["question"] for case in _CASES)


@pytest.mark.parametrize("case", _CASES, ids=range(1, 37))
def test_starter_publication(case):
    """Replay partial extracts, without asserting that a table row answers a full prompt."""
    question = case["question"]
    plan = plan_retrieval(question, [])
    owners = {ticker for ticker, _, _ in case["excerpts"]}
    assert plan.intent == "sec_filing_rag"
    assert plan.ticker == (next(iter(owners)) if len(owners) == 1 else None)
    assert plan.fiscal_year == case["year"]

    answer, deps = _starter_draft(question, case["excerpts"])
    rows = deps.initial_passages
    published, validation, _ = _prepare_answer(
        answer, GroundingValidator(), deps, True, "test", None
    )
    assert validation.is_valid, validation.errors
    assert (
        not published.has_sufficient_evidence and "Partial coverage" in published.answer
    )
    assert [c.chunk_id for c in published.citations] == [r.chunk_id for r in rows]
    for i, citation in enumerate(published.citations, 1):
        assert (
            citation.citation_label == f"[^{i}]"
            and citation.citation_label in published.answer
        )

    assert [c.snippet for c in published.citations] == [r.text for r in rows]
    if "expect_sufficient" in case:
        confident = answer.model_copy(update={"has_sufficient_evidence": True})
        checked, validation, _ = _prepare_answer(
            confident, GroundingValidator(), deps, True, "test", None
        )
        assert validation.is_valid
        assert checked.has_sufficient_evidence is case["expect_sufficient"], (
            checked.answer
        )

    answer.citations[-1].chunk_id = uuid4()
    rejected, validation, _ = _prepare_answer(
        answer, GroundingValidator(), deps, True, "test", None
    )
    assert not validation.is_valid and not rejected.citations


@pytest.mark.parametrize(
    ("question", "intent", "ticker"),
    [
        ("YouTube ad revenue?", "sec_filing_rag", "GOOGL"),
        ("AWS net sales?", "sec_filing_rag", "AMZN"),
        ("How do I skip YouTube ads?", "out_of_domain_refusal", None),
        ("How do I deploy to AWS?", "out_of_domain_refusal", None),
        ("What is EBITDA?", "general_finance", None),
        ("Net sales?", "sec_filing_rag", None),
        ("Compare Apple and Tesla net sales", "sec_filing_rag", "AAPL"),
        ("Compare Apple and YouTube advertising revenues", "sec_filing_rag", None),
        ("Tesla net sales?", "unindexed_issuer_refusal", None),
        ("Should I buy Apple based on net sales?", "trading_advice_refusal", None),
    ],
)
def test_mixed_and_ambiguous_routes(question, intent, ticker):
    route = plan_retrieval(question, [])
    assert (route.intent, route.ticker) == (intent, ticker)


def test_starter_excerpts_match_local_filings():
    corpus = _CHAT.parents[4] / "data" / "markdown"
    if not any(corpus.glob("*/*_10-k_*.md")):
        pytest.skip("Local SEC corpus unavailable")
    sources = {}
    for case in _CASES:
        for ticker, year, snippet in case["excerpts"]:
            key = ticker, year
            if key not in sources:
                files = list((corpus / str(year)).glob(f"{ticker.lower()}_10-k_*.md"))
                assert files, key
                sources[key] = [" ".join(f.read_text().split()) for f in files]
            assert any(snippet in text for text in sources[key]), case["question"]


def _starter_draft(question, excerpts, claim=None):
    rows, claims, citations = [], [], []
    for i, (ticker, year, snippet) in enumerate(excerpts, 1):
        chunk = uuid4()
        rows.append(
            RetrievedPassage(
                chunk_id=chunk,
                document_id=uuid4(),
                ticker=ticker,
                company_name=ticker,
                fiscal_year=year,
                filing_type="10-K",
                filing_date="",
                chunk_index=i,
                text=snippet,
                full_context_text=snippet,
                rrf_score=0.1,
            )
        )
        claims.append(Claim(text=claim or snippet, citation_ids=[i]))
        citations.append(
            DraftCitation(
                chunk_id=chunk,
                ticker=ticker,
                fiscal_year=year,
                citation_id=i,
                snippet=snippet,
            )
        )
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=rows, question=question)
    draft = AnswerDraft(
        answer=claims, citations=citations, has_sufficient_evidence=claim is not None
    )
    answer = _resolve_draft(draft, deps)
    return answer, deps


@pytest.mark.parametrize("case", _CASES, ids=range(1, 37))
def test_incomplete_starter(case):
    """Simulate a model incorrectly asserting that one cited fragment is sufficient."""
    excerpt = case["excerpts"][0]
    answer, deps = _starter_draft(
        case["question"], [excerpt], case.get("partial_claim", excerpt[2])
    )
    published, validation, _ = _prepare_answer(
        answer, GroundingValidator(), deps, True, "test", None
    )
    assert validation.is_valid, validation.errors
    assert published.citations and answer.has_sufficient_evidence
    assert not published.has_sufficient_evidence, case["omitted"]
    assert "Partial coverage" in published.answer


def _annual(*measures, start=2023, end=2024):
    return [
        f"FY{year} {measure}." for year in range(start, end + 1) for measure in measures
    ]


# Synthetic filing sentences exercise the contract, not historical values.
_COMPLETE = {
    3: ["Data Center revenue growth was driven by enterprise demand."],
    4: ["Intelligent Cloud revenue was $12 billion.", "Azure revenue grew 18%."],
    5: ["Additions to property and equipment for cloud and AI were $12 billion."],
    6: [
        "Commercial remaining performance obligations were $10 billion.",
        "We expect to recognize 40% over the next twelve months and the remainder thereafter.",
    ],
    7: _annual(
        "Google Cloud revenue was $10 billion",
        "Google Cloud operating income was $1 billion",
    ),
    8: _annual("YouTube ads revenue was $5 billion", start=2022),
    9: ["TAC represented 20% of advertising revenues."],
    10: _annual(
        "AWS net sales were $10 billion",
        "AWS operating income was $2 billion",
        "AWS operating margin was 20%",
    ),
    11: _annual("Advertising services revenue was $7 billion"),
    12: [
        *_annual("Free cash flow was $3 billion"),
        "Free cash flow equals operating cash flow less purchases of property and equipment.",
    ],
    13: _annual(
        "Customer A accounted for 12% of revenue",
        "Customer B accounted for 14% of revenue",
        start=2024,
        end=2025,
    ),
    14: [
        "Gross margin expanded by 3 percentage points between FY2023 and FY2024 due to lower costs."
    ],
    15: [
        "Data Center Compute revenue was $5 billion.",
        "Data Center Networking revenue was $1 billion.",
    ],
    16: ["Share repurchases totaled $5 billion.", "Dividends paid totaled $1 billion."],
    17: _annual("Greater China net sales were $7 billion", start=2022),
    18: [
        "Products gross margin increased due to cost savings.",
        "Services gross margin expanded due to mix.",
    ],
    22: [
        "Net sales were $10 billion.",
        "Gross margin was $5 billion.",
        "Net income was $1 billion.",
    ],
    23: [
        "The Activision Blizzard acquisition contributed to growth in More Personal Computing."
    ],
    24: _annual("Employee severance and related charges were $1 billion"),
    25: _annual(
        "Research and development expenses were $2 billion",
        "R&D represented 10% of revenue",
    ),
    26: _annual(
        "Wearables, Home and Accessories net sales were $3 billion", start=2022
    ),
    27: [
        "Productivity and Business Processes revenue grew due to higher demand.",
        "Office 365 Commercial growth was driven by higher revenue per user.",
    ],
    28: [
        *_annual("Fulfillment costs were $7 billion", "Shipping costs were $3 billion"),
        "Fulfillment and shipping costs were flat with growth of 0%.",
    ],
    29: [
        "Inventory purchase obligations were $8 billion.",
        "Inventories were $4 billion.",
    ],
    30: [
        "Google Services operating income was $8 billion.",
        "Google Services operating margin was 20%.",
    ],
    31: ["Foreign exchange rates had an unfavorable impact on net sales in 2024."],
    32: _annual("International operating income was $3 billion", start=2022),
    33: [
        "Cash dividends declared per common share totaled $3.00.",
        "Dividends paid per common share totaled $3.00.",
    ],
    34: [
        *_annual("Automotive revenue was $1 billion", start=2024, end=2025),
        "Automotive revenue growth was driven by demand for autonomous driving systems.",
    ],
    36: ["Google subscriptions, platforms and devices revenue was $5 billion."],
}


@pytest.mark.parametrize("number", _COMPLETE)
def test_complete_starter(number):
    case = _CASES[number - 1]
    ticker, year, _ = case["excerpts"][0]
    excerpts = [(ticker, year, text) for text in _COMPLETE[number]]
    answer, deps = _starter_draft(case["question"], excerpts)
    answer.has_sufficient_evidence = True
    published, validation, _ = _prepare_answer(
        answer, GroundingValidator(), deps, True, "test", None
    )
    assert validation.is_valid, validation.errors
    assert published.has_sufficient_evidence, published.answer


@pytest.mark.anyio
@pytest.mark.parametrize("number", _COMPLETE)
async def test_starter_correction_budget(number):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import create_document_agent
    from app.assistant.coverage import answer_gaps

    case = _CASES[number - 1]
    excerpt = case["excerpts"][0]
    text = case.get("partial_claim", excerpt[2])
    answer, deps = _starter_draft(case["question"], [excerpt], text)
    gaps = answer_gaps(case["question"], answer)
    assert gaps
    citation = answer.citations[0].model_dump(mode="json", exclude={"citation_label"})
    calls = []

    def repeat_omission(messages, info):
        calls.append(str(messages))
        content = {
            "answer": [{"text": text, "citation_ids": [1]}],
            "citations": [{**citation, "citation_id": 1}],
        }
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, content)])

    agent = create_document_agent(model=FunctionModel(repeat_omission))
    result = await agent.run(case["question"], deps=deps)
    assert len(calls) == 2
    assert all(gap in calls[1] for gap in gaps)
    published, validation, _ = _prepare_answer(
        result.output, GroundingValidator(), deps, True, "test", None
    )
    assert validation.is_valid and published.citations
    assert not published.has_sufficient_evidence


@pytest.mark.parametrize(
    ("number", "index", "gap"),
    [
        (7, 1, "operating income or loss FY2023"),
        (8, 1, "YouTube ads FY2023"),
        (10, 5, "margin FY2024"),
        (13, 2, "Customer A FY2025"),
        (25, 1, "percentage FY2023"),
        (26, 1, "Wearables FY2023"),
        (32, 1, "operating income or loss FY2023"),
    ],
)
def test_period_cannot_borrow_another_claim_or_excerpt(number, index, gap):
    from app.assistant.coverage import answer_gaps

    case = _CASES[number - 1]
    ticker, year, _ = case["excerpts"][0]
    excerpts = [(ticker, year, text) for text in _COMPLETE[number]]
    answer, _ = _starter_draft(case["question"], excerpts)
    answer.has_sufficient_evidence = True
    citation = answer.citations[index]
    assert gap in answer_gaps(
        case["question"],
        answer,
        verified=[c for c in answer.citations if c != citation],
    )
    citation.snippet = "Unrelated expenses were $1 billion."
    assert gap in answer_gaps(case["question"], answer)


@pytest.mark.parametrize(
    ("number", "original", "replacement", "gap"),
    [
        (
            7,
            "Google Cloud operating income",
            "Google Services operating income",
            "operating income",
        ),
        (9, "TAC", "Expenses", "percentage"),
        (10, "AWS operating margin", "International operating margin", "margin"),
        (25, "R&D represented", "Advertising represented", "percentage"),
        (31, "net sales", "expenses", "currency impact"),
        (33, "Dividends paid per common share", "Total dividends paid", "payment"),
    ],
)
def test_unrelated_filing_fact_cannot_fill_gap(number, original, replacement, gap):
    from app.assistant.coverage import answer_gaps

    case = _CASES[number - 1]
    ticker, year, _ = case["excerpts"][0]
    excerpts = [
        (ticker, year, text.replace(original, replacement))
        for text in _COMPLETE[number]
    ]
    answer, _ = _starter_draft(case["question"], excerpts)
    answer.has_sufficient_evidence = True
    assert any(gap in item for item in answer_gaps(case["question"], answer))
