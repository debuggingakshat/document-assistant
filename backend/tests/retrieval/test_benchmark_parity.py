"""Exercise production routing and ranking with only external I/O replaced."""

import sys
from dataclasses import replace
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest

from app.retrieval import retriever as production
from app.retrieval.models import RetrievedChunk
from scripts import run_eval_benchmark as bench


@pytest.fixture
def pipeline(monkeypatch):
    case = bench.BENCHMARK_QUERIES[0]
    chunks = [
        RetrievedChunk(
            id=UUID(int=i),
            document_id=UUID(int=50),
            chunk_index=i,
            chunk_text="unrelated" if i != 7 else case.target_terms[0],
            token_count=10,
            ticker="AAPL",
            company_name="Apple",
            fiscal_year=2024,
            filing_type="10-K",
            filing_date="2024-11-01",
            metadata={
                "accession_number": case.accession,
                "is_table": i == 7,
                "headings": ["Item 7"] if i == 7 else [],
            },
        )
        for i in range(1, 18)
    ]

    def search(
        conn, query_text=None, ticker=None, fiscal_year=None, limit=None, **kwargs
    ):
        return chunks if ticker == "AAPL" and fiscal_year == 2024 else []

    keyword = Mock(side_effect=search)
    semantic = Mock(side_effect=search)
    for module in (bench, production):
        monkeypatch.setattr(module, "search_keyword", keyword)
        monkeypatch.setattr(module, "search_semantic", semantic)
    neighbors = Mock(return_value={2: case.target_terms[0]})
    monkeypatch.setattr(production, "fetch_neighbor_chunks", neighbors)
    retriever = production.Retriever(engine=MagicMock(), embedder=Mock())
    retriever.reranker.rerank = Mock(wraps=retriever.reranker.rerank)
    return retriever, keyword, neighbors


@pytest.mark.anyio
async def test_real_chat_pipeline(pipeline):
    retriever, keyword, neighbors = pipeline
    case = replace(bench.BENCHMARK_QUERIES[0], query="Apple capex 2024")
    scores = await bench.run_retrieval_ablation([case], retriever)
    assert scores["baseline_rrf"]["hit_at_5"] == 0
    for mode in ("fixed", "chat"):
        assert scores[mode]["hit_at_1"] == 100
    assert retriever.reranker.rerank.call_count == 2
    for call in retriever.reranker.rerank.call_args_list:
        candidates = call.kwargs["candidates"]
        assert {c.chunk.chunk_index for c in candidates} == set(range(1, 18))
        target = next(c for c in candidates if c.chunk.chunk_index == 7)
        assert target.rrf_score == pytest.approx(2 / 47 * 1.1 * 1.08)
        assert call.kwargs["top_n"] == 5
    assert (
        keyword.call_args.kwargs["query_text"] == 'Apple capex 2024 OR Apple "property and equipment" 2024'
    )
    neighbors.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("query", "calls"), [("Apple 2023", 2), ("Apple revenue", 2), ("Hello", 1)]
)
async def test_inference_does_not_borrow_labels(pipeline, query, calls):
    retriever, keyword, _ = pipeline
    case = replace(bench.BENCHMARK_QUERIES[0], query=query)
    scores = await bench.run_retrieval_ablation([case], retriever)
    assert scores["fixed"]["hit_at_1"] == 100
    assert scores["chat"]["hit_at_5"] == 0
    assert keyword.call_count == calls + 1  # plus raw baseline


def test_neighbor_text_is_not_a_hit(pipeline):
    retriever, _, _ = pipeline
    case = bench.BENCHMARK_QUERIES[0]
    passages = retriever.retrieve(case.query, case.ticker, case.fiscal_year, expand_neighbors=True)
    other = next(p for p in passages if p.chunk_index == 1)
    assert case.target_terms[0] in other.full_context_text
    assert not case.matches(other)
    assert not case.matches(
        passages[0].model_copy(update={"accession_number": "wrong"})
    )


def test_live_requires_explicit_opt_in(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["benchmark"])
    monkeypatch.setattr(
        bench, "run_retrieval_ablation", Mock(side_effect=AssertionError)
    )
    with pytest.raises(SystemExit) as exc:
        bench.main()
    assert exc.value.code == 2


@pytest.mark.anyio
async def test_skipped_chat_stays_in_denominator(pipeline):
    retriever, _, _ = pipeline
    case = bench.BENCHMARK_QUERIES[0]
    scores = await bench.run_retrieval_ablation(
        [case, replace(case, query="Hello")], retriever
    )
    assert scores["fixed"]["mrr_at_5"] == 1
    assert scores["chat"] == {
        "hit_at_1": 50,
        "hit_at_3": 50,
        "hit_at_5": 50,
        "mrr_at_5": 0.5,
    }


@pytest.mark.parametrize(("stable", "passed"), [(True, 10), (False, 11), (True, 11)])
def test_cli_records_outcome(pipeline, monkeypatch, stable, passed):
    retriever, _, _ = pipeline
    monkeypatch.setattr(sys, "argv", ["benchmark", "--live"])
    monkeypatch.setattr(bench, "Retriever", lambda: retriever)
    monkeypatch.setattr(bench, "BENCHMARK_QUERIES", bench.BENCHMARK_QUERIES[:1])
    corpus = {"accessions": [bench.BENCHMARK_QUERIES[0].accession]}
    monkeypatch.setattr(bench, "run_metadata", lambda _: {"corpus": corpus})
    monkeypatch.setattr(bench, "corpus_revision", lambda _: corpus if stable else {})
    save = Mock()
    monkeypatch.setattr(bench, "save_run", save)
    monkeypatch.setattr(
        bench, "run_grounding_benchmark", lambda: {"tests_passed": passed, "total": 11}
    )
    if stable and passed == 11:
        bench.main()
    else:
        with pytest.raises(SystemExit) as exc:
            bench.main()
        assert exc.value.code == 1
    report = save.call_args.args[0]
    assert report["checks_passed"] == (stable and passed == 11)
    assert report["sample_size"] == len(report["queries"]) == 1
    assert report["answers"] == []
    assert report["queries"][0]["ranks"]["chat"] == 1
