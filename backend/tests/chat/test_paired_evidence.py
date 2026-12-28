from uuid import uuid4

import pytest

from app.assistant.coverage import supported_trends
from app.assistant.schemas import CitationItem, GroundedAnswer


@pytest.mark.parametrize(
    "verb",
    [
        "remained similarly urgent",
        "remained comparable in urgency",
        "remained similar in urgency",
        "were equally urgent",
        "remained unchanged in urgency",
    ],
)
@pytest.mark.parametrize(
    "detail",
    [
        "stock price",
        "lead times",
        "delivery schedules",
        "export controls",
        "shortages",
        "manufacturing yields",
        "price increases",
        "water supply",
    ],
)
def test_no_detail_transfer(verb, detail):
    early = "Dependence on suppliers could disrupt production."
    late = f"Dependence on suppliers could disrupt production and affect {detail}."
    cs = [
        CitationItem(
            chunk_id=uuid4(),
            fiscal_year=2021 + i,
            ticker="AAPL",
            snippet=s,
            citation_label=f"[^{i + 1}]",
        )
        for i, s in enumerate([early, late])
    ]
    answer = GroundedAnswer(
        answer=f"Apple supplier disclosures {verb} about {detail} [^1][^2].",
        citations=cs,
    )
    assert not supported_trends(answer, "Compare supplier warnings.").citations
    cs[0].snippet = late
    assert supported_trends(answer, "Compare supplier warnings.") is answer


@pytest.mark.parametrize(
    "effect",
    [
        "raised profits",
        "lifted earnings",
        "boosted gross margins",
        "improved profitability",
        "increased operating profit",
        "led to higher earnings",
        "drove margin growth",
        "caused higher income",
        "translated into profit",
        "brought about higher earnings",
    ],
)
@pytest.mark.parametrize(
    "subject", ["Generative AI", "Automation", "Cloud investment", "Productivity"]
)
def test_causal_inference(subject, effect):
    from app.grounding.evidence import _CAUSE, is_causal_gap
    from app.grounding.validator import GroundingValidator
    from app.retrieval.models import RetrievedPassage

    statement = f"{subject} {effect}"
    assert _CAUSE.search(statement)
    assert is_causal_gap(f"The retrieved passages do not prove that {statement}.")
    assert not is_causal_gap(
        f"The retrieved passages do not prove that {statement}, but it did."
    )
    p = RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker="MSFT",
        company_name="Microsoft",
        fiscal_year=2025,
        filing_type="10-K",
        filing_date="",
        chunk_index=1,
        text="",
        full_context_text="",
        rrf_score=1,
    )
    for text, valid in [
        (f"{subject} was discussed. Earnings rose.", False),
        (statement + ".", True),
    ]:
        p.text = p.full_context_text = text
        c = CitationItem(
            chunk_id=p.chunk_id,
            fiscal_year=2025,
            ticker="MSFT",
            snippet=text,
            citation_label="[^1]",
        )
        a = GroundedAnswer(answer=statement + " [^1].", citations=[c])
        assert (
            GroundingValidator().validate(a, [p], requires_evidence=True).is_valid
            == valid
        )


@pytest.mark.parametrize(
    "verb,valid",
    [("expanded", True), ("changed", True), ("narrowed", False), ("removed", False)],
)
def test_disclosure_direction(verb, valid):
    snippets = [
        "Export controls limit sales.",
        "Export controls limit sales and technical support.",
    ]
    cs = [
        CitationItem(
            chunk_id=uuid4(),
            fiscal_year=2021 + i,
            ticker="AAPL",
            snippet=s,
            citation_label=f"[^{i + 1}]",
        )
        for i, s in enumerate(snippets)
    ]
    a = GroundedAnswer(
        answer=f"Apple {verb} the risk factor language [^1][^2].", citations=cs
    )
    assert bool(supported_trends(a, "Compare risk factors.").citations) == valid
    a.answer = a.answer.replace("[^1]", "")
    assert not supported_trends(a, "Compare risk factors.").citations
