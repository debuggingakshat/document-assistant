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
    if case.get("known_gap") and published.has_sufficient_evidence:
        pytest.xfail(f"Accepted without {case['omitted']}")
    assert not published.has_sufficient_evidence, case["omitted"]
    assert "Partial coverage" in published.answer
