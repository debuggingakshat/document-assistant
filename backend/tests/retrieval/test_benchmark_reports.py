"""Offline evidence and reproducibility checks for benchmark runs."""

import json
from dataclasses import asdict
from unittest.mock import AsyncMock, Mock

import pytest

from scripts import run_eval_benchmark as bench
from scripts.benchmark_labels import BENCHMARK_QUERIES


@pytest.mark.anyio
async def test_report_records_misses_and_rank(monkeypatch):
    case = BENCHMARK_QUERIES[0]
    target = Mock(
        ticker=case.ticker,
        fiscal_year=case.fiscal_year,
        filing_type="10-K",
        metadata={"accession_number": case.accession},
        chunk_text=case.target_terms[0],
    )
    miss = Mock(ticker="AMZN")
    monkeypatch.setattr(
        bench,
        "raw_baselines",
        lambda *_: {"dense": [miss, target, target], "sparse": []},
    )
    retriever = Mock(retrieve_async=AsyncMock(return_value=[]))
    rows = []
    summary = await bench.run_retrieval_ablation([case], retriever, records=rows)
    assert rows[0]["case"] == asdict(case)
    assert rows[0]["ranks"] == {"dense": 2, "sparse": None, "fixed": None, "chat": None}
    assert summary["dense"]["mrr_at_5"] == 0.5
    assert rows[0]["route"]["ticker"] == "AAPL"


def test_holdout_is_disjoint():
    from scripts.benchmark_holdout import HOLDOUT, RESPONSE_CASES

    assert {q.accession for q in HOLDOUT}.isdisjoint(
        q.accession for q in BENCHMARK_QUERIES
    )
    assert len({q.id for q in [*HOLDOUT, *BENCHMARK_QUERIES]}) == 21
    assert len(RESPONSE_CASES) == 2


def test_report_files_are_distinct(tmp_path):
    from scripts.benchmark_report import save_run

    a = save_run({"sample_size": 1}, tmp_path)
    b = save_run({"sample_size": 2}, tmp_path)
    assert a != b
    assert json.loads(a.read_text())["sample_size"] == 1


@pytest.mark.anyio
async def test_answer_review_has_separate_denominators(monkeypatch):
    from app.assistant.schemas import GroundedAnswer
    from scripts import benchmark_review as review

    retriever = Mock(retrieve_async=AsyncMock(return_value=[]))
    monkeypatch.setattr(review, "create_document_agent", Mock())
    answer = GroundedAnswer(
        answer="No supporting passage.", has_sufficient_evidence=False
    )
    run = AsyncMock(return_value=(Mock(output=answer), "mock-model"))
    monkeypatch.setattr(review, "_run_agent_with_failover", run)
    reviews = await review.capture_answers(retriever)
    assert len(reviews) == 8
    assert all(row["model"] == "mock-model" for row in reviews)
    assert all(
        call.args[1] == row["query"]
        for call, row in zip(run.await_args_list, reviews, strict=True)
    )
    with pytest.raises(ValueError, match="Complete"):
        review.score_reviews(reviews)
    for row in reviews:
        row["review"] = dict.fromkeys(row["review"], True)
    reviews[0]["review"]["claims_correct"] = False
    reviews[-1]["review"]["refuse"] = False
    assert review.score_reviews(reviews) == {
        "claims_correct": {"passed": 5, "total": 6},
        "quotes_faithful": {"passed": 6, "total": 6},
        "refuse": {"passed": 0, "total": 1},
        "clarify": {"passed": 1, "total": 1},
    }
    with pytest.raises(ValueError, match="duplicate"):
        review.score_reviews([*reviews[:-1], reviews[0]])


def test_corpus_fingerprint_and_metadata(monkeypatch):
    from unittest.mock import MagicMock

    from app.retrieval.retriever import Retriever
    from scripts import benchmark_report as report

    engine = MagicMock()
    retriever = Retriever(
        engine=engine, embedder=Mock(model_name="test-model", dimensions=768)
    )
    monkeypatch.setattr(
        report.subprocess,
        "check_output",
        lambda args, **kwargs: "abc" if args[1] == "rev-parse" else "",
    )
    execute = engine.connect.return_value.__enter__.return_value.execute
    execute.return_value = [("doc", "AAPL", 2024, "10-K", "digest", "a", 3, 3)]
    first = report.run_metadata(retriever)
    assert first["commit"] == "abc" and not first["dirty"]
    assert first["settings"]["embedding_model"] == "test-model"
    assert first["settings"]["chat_rrf_k"] == 40
    assert first["corpus"]["chunks"] == 3
    execute.return_value = [("doc", "AAPL", 2024, "10-K", "digest", "b", 3, 3)]
    assert first["corpus"]["revision"] != report.corpus_revision(engine)["revision"]
    execute.return_value = []
    with pytest.raises(ValueError, match="Missing"):
        report.corpus_revision(engine)


def test_no_generation_on_development_set(monkeypatch):
    import sys

    monkeypatch.setattr(sys, "argv", ["benchmark", "--live", "--answers"])
    monkeypatch.setattr(bench, "Retriever", Mock(side_effect=AssertionError))
    with pytest.raises(SystemExit) as exc:
        bench.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("failed", [True, False])
def test_holdout_cli(monkeypatch, tmp_path, failed):
    import sys

    from scripts import benchmark_review
    from scripts.benchmark_holdout import HOLDOUT, HOLDOUT_VERSION
    from scripts.benchmark_report import save_run

    monkeypatch.setattr(sys, "argv", ["benchmark", "--live", "--holdout", "--answers"])
    monkeypatch.setattr(
        bench, "Retriever", lambda: Mock(retrieve_async=AsyncMock(return_value=[]))
    )
    corpus = {"accessions": [q.accession for q in HOLDOUT]}
    monkeypatch.setattr(bench, "run_metadata", lambda _: {"corpus": corpus})
    monkeypatch.setattr(bench, "corpus_revision", lambda _: corpus)
    monkeypatch.setattr(
        bench,
        "raw_baselines",
        lambda *_: {"dense": [], "sparse": [], "baseline_rrf": []},
    )
    monkeypatch.setattr(bench, "save_run", lambda report: save_run(report, tmp_path))
    monkeypatch.setattr(
        benchmark_review, "capture_answers", AsyncMock(return_value=[{}] * 8)
    )
    if failed:

        async def interrupted(_retriever, *, reviews):
            reviews.append({"id": "16"})
            raise TimeoutError("private details")

        benchmark_review.capture_answers.side_effect = interrupted
        with pytest.raises(SystemExit) as error:
            bench.main()
        assert error.value.code == 1
    else:
        bench.main()
    report = json.loads(next(tmp_path.glob("*.json")).read_text())
    assert report["sample_size"] == 6
    assert report["answer_sample_size"] == (1 if failed else 8)
    assert report["checks_passed"] is not failed
    if failed:
        assert report["answers"] == [{"id": "16"}]
        assert report["answer_error"] == "TimeoutError"
        assert "private details" not in json.dumps(report)
    assert report["label_version"] == HOLDOUT_VERSION
    assert report["validator_fixtures"]["tests_passed"] == 11
    assert all(
        len(row["ranks"]) == 5 and all(v is None for v in row["ranks"].values())
        for row in report["queries"]
    )
    assert report["retrieval"]["chat"]["hit_at_5"] == 0
