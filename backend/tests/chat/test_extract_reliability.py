"""Independent examples for extract completion and coverage."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.assistant.agent import DocumentAgentDeps, _resolve_draft
from app.assistant.schemas import AnswerDraft, Claim, DraftCitation
from app.chat.orchestrator import _prepare_answer
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


def _replay(rows, question="Apple results in FY2024"):
    passages, claims, citations = [], [], []
    for i, (ticker, text, claim, snippet) in enumerate(rows, 1):
        passage = RetrievedPassage(
            chunk_id=uuid4(),
            document_id=uuid4(),
            ticker=ticker,
            company_name=ticker,
            fiscal_year=2024,
            filing_type="10-K",
            filing_date="",
            chunk_index=i,
            text=text,
            full_context_text=text,
            is_table=text.startswith("|"),
            rrf_score=1,
        )
        passages.append(passage)
        claims.append(Claim(text=claim, citation_ids=[i]))
        citations.append(
            DraftCitation(
                citation_id=i,
                chunk_id=passage.chunk_id,
                ticker=ticker,
                fiscal_year=2024,
                snippet=snippet,
            )
        )
    deps = DocumentAgentDeps(
        retriever=Mock(), initial_passages=passages, question=question
    )
    draft = _resolve_draft(AnswerDraft(answer=claims, citations=citations), deps)
    published, validation, _ = _prepare_answer(
        draft, GroundingValidator(), deps, True, "offline", None
    )
    return published, validation


def test_restore_qualifier_in_visible_claim_and_citation():
    claim = "Growth was driven by higher volumes"
    sentence = claim + ", partly offset by lower prices."
    result, check = _replay([("AAPL", sentence, claim, claim)])
    assert check.is_valid
    assert "partly offset by lower prices" in result.answer
    assert result.citations[0].snippet == sentence


@pytest.mark.parametrize("prefix", ["It is incorrect that ", "The filing denies that "])
def test_cannot_restore_cause_from_middle_of_denial(prefix):
    claim = "Growth was driven by higher volumes"
    _, check = _replay([("AAPL", prefix + claim + " in Europe.", claim, claim)])
    assert not check.is_valid


def test_copied_row_keeps_scale_and_section():
    row = "Hardware | $480 | $460"
    table = "| (In millions) | 2024 | 2023 |\n| Sales | | |\n| " + row + " |"
    result, check = _replay([("AAPL", table, row, row)])
    assert check.is_valid
    assert result.citations[0].snippet == table


@pytest.mark.parametrize(
    "header,claim",
    [
        ("2024 (forecast)", "| Hardware | $480 | $460 |"),
        ("2024", "| Hardware | $460 | $480 |"),
        ("2024", "| Hardware | $48 | $460 |"),
    ],
)
def test_row_repair_cannot_hide_forecast_or_change_cells(header, claim):
    table = f"| (In millions) | {header} | 2023 |\n| Hardware | $480 | $460 |"
    _, check = _replay([("AAPL", table, claim, table)])
    assert not check.is_valid


@pytest.mark.parametrize("snippet", ["@1", "Repurchases were $9 million."])
def test_undated_claim_cannot_borrow_filing_year(snippet):
    text = "Repurchases were $9 million. The comparison covers 2023 and 2024."
    result, check = _replay(
        [("AAPL", text, "Repurchases were $9 million.", snippet)],
        "How much did Apple spend on repurchases in 2024?",
    )
    assert check.is_valid
    assert not result.has_sufficient_evidence


@pytest.mark.parametrize(
    "sales,complete",
    [
        ("AWS sales increased by $3 billion.", False),
        ("AWS sales increased 12% to $28 billion.", True),
        ("AWS sales were $28 billion.", False),
    ],
)
def test_each_business_needs_both_level_and_change(sales, complete):
    question = "Compare Amazon AWS and Microsoft Cloud revenue and growth in 2024."
    cloud = "Microsoft Cloud revenue grew 13% to $35 billion."
    result, check = _replay(
        [("AMZN", sales, sales, sales), ("MSFT", cloud, cloud, cloud)], question
    )
    assert check.is_valid
    assert result.has_sufficient_evidence is complete
