from unittest.mock import Mock
from uuid import uuid4

import pytest

from app.assistant.agent import DocumentAgentDeps, _resolve_draft
from app.assistant.schemas import AnswerDraft, Claim
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


def source(text):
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
        rrf_score=1,
    )


@pytest.mark.parametrize("position", range(1, 11))
@pytest.mark.parametrize("offset", [0, 1, 2, 3, 4])
def test_registered(position, offset):
    passages = [
        source(
            "Microsoft reported sales. Microsoft sold software. Microsoft disclosed risks."
        )
        for _ in range(position)
    ]
    code = 10000 * position + offset
    draft = AnswerDraft(
        answer=[Claim(text="Microsoft disclosed results.", citation_ids=[code, code])]
    )
    resolved = _resolve_draft(
        draft, DocumentAgentDeps(retriever=Mock(), initial_passages=passages)
    )
    result = GroundingValidator().validate(resolved, passages, requires_evidence=True)
    assert result.is_valid == (1 <= offset <= 3)
    if result.is_valid:
        (item,) = result.verified_citations
        assert (
            item.chunk_id == passages[-1].chunk_id
            and resolved.answer.count("[^1]") == 1
        )
        assert (
            item.snippet == passages[-1].text.split(". ")[offset - 1].rstrip(".") + "."
        )


@pytest.mark.parametrize(
    "metric", ["revenue", "cash", "operating income", "sales", "inventory"]
)
@pytest.mark.parametrize(
    "invalid",
    [
        "$900 billion",
        "$30",
        "$2 billion",
        "$4 million",
        "$1 million",
        "99%",
        "$42 million",
        "$400",
        "$3",
        "$760",
    ],
)
def test_claim_recovery(metric, invalid):
    from app.chat.orchestrator import _prepare_answer

    p = source(f"Microsoft reported {metric} of $10 million.")
    deps = DocumentAgentDeps(
        retriever=Mock(), initial_passages=[p], question=f"Microsoft {metric}?"
    )
    draft = AnswerDraft(
        answer=[
            Claim(text=p.text, citation_ids=[10001]),
            Claim(
                text=f"Microsoft reported {metric} of {invalid}.", citation_ids=[10001]
            ),
            Claim(
                text="Therefore Microsoft was the most profitable.",
                citation_ids=[10001],
            ),
        ]
    )
    a, check, _ = _prepare_answer(
        _resolve_draft(draft, deps), GroundingValidator(), deps, True, "m", None
    )
    assert check.is_valid and len(a.citations) == 1 and metric in a.answer
    assert "Partial coverage" in a.answer and not a.has_sufficient_evidence
    assert invalid not in a.answer and "Therefore" not in a.answer
