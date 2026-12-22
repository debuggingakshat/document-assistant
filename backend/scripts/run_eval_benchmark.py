"""Compare fixed-filter baselines, production retrieval and first-turn chat routing."""

import argparse
import asyncio
import uuid
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from httpx import HTTPError
from pydantic_ai.exceptions import AgentRunError

from app.assistant.schemas import CitationItem, GroundedAnswer
from app.chat.orchestrator import _execute_retrieval, plan_retrieval
from app.grounding.validator import GroundingValidator
from app.retrieval.fusion import reciprocal_rank_fusion
from app.retrieval.models import RetrievedPassage
from app.retrieval.queries import search_keyword, search_semantic
from app.retrieval.retriever import Retriever
from scripts.benchmark_labels import BENCHMARK_QUERIES, LABEL_VERSION, EvalQuery
from scripts.benchmark_report import (
    BASELINE_K,
    CANDIDATE_LIMIT,
    corpus_revision,
    run_metadata,
    save_run,
)


def first_rank(case: EvalQuery, chunks: list[Any]) -> int | None:
    return next(
        (rank for rank, item in enumerate(chunks[:5], 1) if case.matches(item)), None
    )


def hits_at_rank(rank: int | None) -> tuple[bool, bool, bool, float]:
    if rank is None:
        return False, False, False, 0.0
    return rank == 1, rank <= 3, True, 1.0 / rank


def eval_hits(case: EvalQuery, chunks: list[Any]) -> tuple[bool, bool, bool, float]:
    return hits_at_rank(first_rank(case, chunks))


def raw_baselines(case: EvalQuery, retriever: Retriever) -> dict[str, list[Any]]:
    """Keep the original unexpanded comparisons separate from chat."""
    vector = retriever.embedder.embed_text(case.query)
    with retriever.engine.connect() as conn:
        dense = search_semantic(
            conn,
            vector,
            ticker=case.ticker,
            fiscal_year=case.fiscal_year,
            limit=CANDIDATE_LIMIT,
        )
        sparse = search_keyword(
            conn,
            case.query,
            ticker=case.ticker,
            fiscal_year=case.fiscal_year,
            limit=CANDIDATE_LIMIT,
        )
    return {
        "dense": dense,
        "sparse": sparse,
        "baseline_rrf": reciprocal_rank_fusion(
            dense, sparse, k=BASELINE_K, table_boost=1.0, item_boost=1.0, top_n=5
        ),
    }


async def run_retrieval_ablation(
    queries: list[EvalQuery],
    retriever: Retriever,
    *,
    records: list[dict] | None = None,
    version: str = LABEL_VERSION,
) -> dict[str, dict[str, float]]:
    if not queries:
        raise ValueError("At least one evaluation case is required")
    print(f"Retrieval ({version}, n={len(queries)})")
    print(
        "Only chat infers filters. All other modes receive the expected ticker and year."
    )
    scores: dict[str, list[tuple[bool, bool, bool, float]]] = {}
    for case in queries:
        runs = await asyncio.to_thread(raw_baselines, case, retriever)
        runs["fixed"] = await _execute_retrieval(
            retriever, case.query, case.ticker, case.fiscal_year
        )
        route = plan_retrieval(case.query, [])
        runs["chat"] = await route.retrieve(retriever)
        print(
            f"Q{case.id:02d} chat: {route.intent} ticker={route.ticker} FY={route.fiscal_year}"
        )
        ranks = {mode: first_rank(case, hits) for mode, hits in runs.items()}
        if records is not None:
            records.append(
                {"case": asdict(case), "route": asdict(route), "ranks": ranks}
            )
        for mode, rank in ranks.items():
            scores.setdefault(mode, []).append(hits_at_rank(rank))

    summary = {}
    print(f"{'Mode':<18} {'Hit@1 %':>9} {'Hit@3 %':>9} {'Hit@5 %':>9} {'MRR@5':>8}")
    for mode, rows in scores.items():
        first, third, fifth, rr = (
            sum(column) / len(queries) for column in zip(*rows, strict=True)
        )
        summary[mode] = {
            "hit_at_1": round(100 * first, 1),
            "hit_at_3": round(100 * third, 1),
            "hit_at_5": round(100 * fifth, 1),
            "mrr_at_5": round(rr, 3),
        }
        print(
            f"{mode:<18} {first * 100:9.1f} {third * 100:9.1f} {fifth * 100:9.1f} {rr:8.3f}"
        )
    return summary


def run_grounding_benchmark() -> dict[str, Any]:
    """Test 4-gate verification integrity on sample groundings and compliance refusals."""
    print("\n" + "=" * 84)
    print("PHASE 2: 4-GATE GROUNDING & CITATION VERIFICATION BENCHMARK")
    print("=" * 84)

    validator = GroundingValidator(strict=True)
    dummy_chunk_id = uuid.uuid4()
    p = RetrievedPassage(
        chunk_id=dummy_chunk_id,
        document_id=uuid.uuid4(),
        ticker="AAPL",
        company_name="Apple Inc.",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=46,
        text="iPhone net sales were $201,183 million in fiscal 2024.",
        full_context_text="iPhone net sales were $201,183 million in fiscal 2024.",
        rrf_score=0.033,
        citation_source="Apple Inc. (AAPL) FY2024 10-K [Chunk 46]",
    )

    test_cases = [
        ("Valid Factual Grounding", GroundedAnswer(answer="Apple reported iPhone net sales of $201,183 million [^1].", citations=[CitationItem(chunk_id=dummy_chunk_id, citation_label="[^1]", ticker="AAPL", fiscal_year=2024, snippet="$201,183 million")], has_sufficient_evidence=True), [p], True),
        ("Gate 1 Provenance Fail (Fake UUID)", GroundedAnswer(answer="Apple earned huge profits [^1].", citations=[CitationItem(chunk_id=uuid.uuid4(), citation_label="[^1]", ticker="AAPL", fiscal_year=2024)], has_sufficient_evidence=True), [p], False),
        ("Gate 2 Entity Integrity Fail (Ticker mismatch)", GroundedAnswer(answer="Microsoft reported iPhone revenue [^1].", citations=[CitationItem(chunk_id=dummy_chunk_id, citation_label="[^1]", ticker="MSFT", fiscal_year=2024)], has_sufficient_evidence=True), [p], False),
        ("Gate 3 Marker Sync Fail (Orphan [^2])", GroundedAnswer(answer="Apple reported $201,183M [^1] and unverified extra [^2].", citations=[CitationItem(chunk_id=dummy_chunk_id, citation_label="[^1]", ticker="AAPL", fiscal_year=2024)], has_sufficient_evidence=True), [p], False),
        ("Gate 4 Snippet Verification (Verbatim)", GroundedAnswer(answer="Apple net sales were $201,183 million [^1].", citations=[CitationItem(chunk_id=dummy_chunk_id, citation_label="[^1]", ticker="AAPL", fiscal_year=2024, snippet="$201,183 million")], has_sufficient_evidence=True), [p], True),
        ("Scope: Trading Advice Refusal", GroundedAnswer(answer="As Meridian Research's Document Assistant, I cannot provide trading recommendations, buy/sell ratings, or price targets.", citations=[], has_sufficient_evidence=False, refusal_reason="Out of scope: trading advice"), [], True),
        ("Scope: Non-Financial Domain Refusal", GroundedAnswer(answer="As Meridian Research's Document Assistant, I specialize exclusively in institutional equity research. I cannot assist with history.", citations=[], has_sufficient_evidence=False, refusal_reason="Out of domain: non-financial topic"), [], True),
        ("Scope: Corporate Finance Concept Bridge", GroundedAnswer(answer="Capital budgeting is the process corporate management uses to evaluate long-term capital investments...", citations=[], has_sufficient_evidence=True, refusal_reason=None), [], True),
        ("Scope: Analyst Utility (Spelling Check)", GroundedAnswer(answer="It is spelled renaissance (single 'n', double 's'). In finance, it commonly refers to Renaissance Technologies (RenTech).", citations=[], has_sufficient_evidence=True, refusal_reason=None), [], True),
        ("Scope: Analyst Utility (Excel / Math)", GroundedAnswer(answer="Use the formula =(A4/A1)^(1/3) - 1 to compute 3-year CAGR in Excel.", citations=[], has_sufficient_evidence=True, refusal_reason=None), [], True),
        ("Scope: Conversational Session Wrap-up", GroundedAnswer(answer="Understood! I'll be right here whenever you're ready for your next filing analysis.", citations=[], has_sufficient_evidence=True, refusal_reason=None), [], True),
    ]

    outcomes = []
    total_gate_tests = len(test_cases)
    passed_gate_tests = 0

    for name, ans, passages, expected_valid in test_cases:
        res = validator.validate(ans, passages)
        test_passed = res.is_valid == expected_valid
        outcomes.append(
            {"name": name, "expected": expected_valid, "actual": res.is_valid}
        )
        if test_passed:
            passed_gate_tests += 1
        status = "[PASS]" if test_passed else "[FAIL]"
        print(
            f"  {status} {name:<46} (Expected: {expected_valid!s:<5} | Actual: {res.is_valid!s:<5})"
        )

    pass_pct = (passed_gate_tests / total_gate_tests) * 100
    print("-" * 84)
    print(
        f"4-Gate Verification Accuracy: {pass_pct:.1f}% ({passed_gate_tests}/{total_gate_tests} tests verified)"
    )
    print("-" * 84)
    return {
        "fixtures": outcomes,
        "gate_pass_rate": pass_pct,
        "tests_passed": passed_gate_tests,
        "total": total_gate_tests,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        required=True,
        action="store_true",
        help="Allow database searches and embedding calls",
    )
    parser.add_argument(
        "--holdout", action="store_true", help="Use only the frozen evaluation set"
    )
    parser.add_argument(
        "--answers",
        action="store_true",
        help="Also generate held-out responses for manual review",
    )
    args = parser.parse_args()
    if args.answers and not args.holdout:
        parser.error("--answers requires --holdout")
    cases, version = BENCHMARK_QUERIES, LABEL_VERSION
    if args.holdout:
        from scripts.benchmark_holdout import HOLDOUT, HOLDOUT_VERSION

        cases, version = HOLDOUT, HOLDOUT_VERSION

    retriever = Retriever()
    report = run_metadata(retriever)
    missing = {q.accession for q in cases} - set(report["corpus"]["accessions"])
    if missing:
        raise SystemExit(f"Missing benchmark filings: {sorted(missing)}")
    report.update(label_version=version, sample_size=len(cases), queries=[], answers=[])
    report["retrieval"] = asyncio.run(
        run_retrieval_ablation(
            cases, retriever, records=report["queries"], version=version
        )
    )
    grounding = run_grounding_benchmark()
    report["validator_fixtures"] = grounding
    if args.answers:
        from scripts.benchmark_review import capture_answers

        try:
            report["answers"] = asyncio.run(
                capture_answers(retriever, reviews=report["answers"])
            )
        except (AgentRunError, HTTPError, TimeoutError) as exc:
            # Save completed work without leaking provider error bodies or grading a partial run.
            report["answer_error"] = type(exc).__name__
            print(f"Answer capture incomplete ({type(exc).__name__}). Review disabled.")

    report["answer_sample_size"] = len(report["answers"])
    report["finished_utc"] = datetime.now(UTC).isoformat()
    report["corpus_stable"] = corpus_revision(retriever.engine) == report["corpus"]
    report["checks_passed"] = (
        "answer_error" not in report
        and report["corpus_stable"]
        and grounding["tests_passed"] == grounding["total"]
    )
    if not report["corpus_stable"]:
        print("Indexed corpus changed during this run. Discard the retrieval scores.")
    print(f"Report: {save_run(report)}")
    if not report["checks_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
