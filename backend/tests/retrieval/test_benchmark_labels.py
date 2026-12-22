"""Offline benchmark label regression tests."""

from uuid import uuid4

import pytest

from app.retrieval.models import FusedChunk, RetrievedChunk
from scripts.run_eval_benchmark import BENCHMARK_QUERIES, eval_hits


@pytest.mark.parametrize(("number", "value"), [(10, "115,186"), (14, "304,930")])
def test_segment_revenue(number, value):
    case = BENCHMARK_QUERIES[number - 1]
    assert any(value in term for term in case.target_terms)


def chunk_for(case, text):
    return RetrievedChunk(
        id=uuid4(),
        document_id=uuid4(),
        chunk_index=0,
        chunk_text=text,
        token_count=20,
        ticker=case.ticker,
        company_name=case.ticker,
        fiscal_year=case.fiscal_year,
        filing_type="10-K",
        filing_date="2025-02-26",
        metadata={"accession_number": case.accession},
    )


@pytest.mark.parametrize("case", BENCHMARK_QUERIES, ids=lambda case: str(case.id))
def test_each_case_requires_all_evidence_and_accession(case):
    chunk = chunk_for(case, "\n".join(case.target_terms))
    assert case.matches(chunk)
    assert case.matches(FusedChunk(chunk=chunk, rrf_score=0.1))
    assert not case.matches(chunk.model_copy(update={"metadata": {}}))
    for term in case.target_terms:
        assert not case.matches(
            chunk.model_copy(update={"chunk_text": chunk.chunk_text.replace(term, "")})
        )


@pytest.mark.parametrize(
    "wrong",
    [
        {"ticker": "AAPL"},
        {"fiscal_year": 2023},
        {"filing_type": "10-Q"},
        {"metadata": {"accession_number": "0001018724-24-000008"}},
    ],
)
def test_wrong_filing_cannot_match(wrong):
    case = BENCHMARK_QUERIES[5]
    chunk = chunk_for(case, "Purchases of property and equipment, 2024 = (82,999).")
    assert case.matches(chunk)
    assert not case.matches(chunk.model_copy(update=wrong))


@pytest.mark.parametrize(
    ("number", "good", "bad"),
    [
        (1, "$201,183.", "$201,183.50"),
        (5, "2023 = $14,877", "2022 = $14,877"),
        (6, "(82,999)", "82,999"),
        (9, "269 billion", "269 million"),
        (10, "115,186", "110,362"),
        (11, "Customer A12 %", "Customer A11 %"),
        (14, "304,930", "305,274"),
    ],
)
def test_reject_incorrect_evidence(number, good, bad):
    case = BENCHMARK_QUERIES[number - 1]
    text = " ".join(case.target_terms)
    assert not case.matches(chunk_for(case, text.replace(good, bad)))


def test_first_complete_hit_within_five():
    case = BENCHMARK_QUERIES[9]
    hit = chunk_for(
        case,
        "Data Center, Jan 26, 2025 = $115,186. Compute, Jan 26, 2025 = 102,196. Networking, Jan 26, 2025 = 12,990.",
    )
    miss = chunk_for(case, "Data Center, Jan 26, 2025 = $115,186.")
    assert eval_hits(case, [miss, hit, hit]) == (False, True, True, 0.5)
    assert eval_hits(case, [miss] * 4 + [hit]) == (False, False, True, 0.2)
    assert eval_hits(case, [miss] * 5 + [hit]) == (False, False, False, 0)
