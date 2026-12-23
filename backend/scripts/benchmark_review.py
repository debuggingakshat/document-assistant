"""Optional answer capture and offline scoring of separately reviewed outcomes."""

import argparse
import json
from pathlib import Path

from app.assistant.agent import DocumentAgentDeps, create_document_agent
from app.chat.orchestrator import (
    _publishable_answer,
    _run_agent_with_failover,
    plan_retrieval,
)
from app.grounding.validator import GroundingValidator
from app.retrieval.retriever import Retriever
from scripts.benchmark_holdout import HOLDOUT, HOLDOUT_VERSION, RESPONSE_CASES


def prompts() -> list[tuple[str, str, str]]:
    facts = [(str(q.id), q.query, "answer") for q in HOLDOUT]
    return facts + [(key, prompt, key) for key, prompt in RESPONSE_CASES.items()]


async def capture_answers(
    retriever: Retriever, *, reviews: list[dict] | None = None
) -> list[dict]:
    agent = create_document_agent()
    validator = GroundingValidator(strict=True)
    if reviews is None:
        reviews = []
    for case_id, query, expected in prompts():
        route = plan_retrieval(query, [])
        deps = DocumentAgentDeps(
            retriever=retriever,
            initial_passages=await route.retrieve(retriever),
            intent=route.intent,
        )
        result, model = await _run_agent_with_failover(agent, query, deps)
        validation = validator.validate(
            result.output,
            deps.all_retrieved_passages,
            requires_evidence=route.is_filing,
        )
        answer = _publishable_answer(result.output, validation)
        metrics = (
            ["claims_correct", "quotes_faithful"]
            if expected == "answer"
            else [expected]
        )
        reviews.append(
            {
                "id": case_id,
                "query": query,
                "expected": expected,
                "model": model,
                "validator_passed": validation.is_valid,
                "sources": {
                    str(p.chunk_id): {
                        "accession": p.accession_number,
                        "chunk_index": p.chunk_index,
                    }
                    for p in deps.all_retrieved_passages
                    if any(c.chunk_id == p.chunk_id for c in answer.citations)
                },
                "answer": answer.model_dump(mode="json"),
                "review": dict.fromkeys(metrics),
            }
        )
    return reviews


def score_reviews(rows: list[dict]) -> dict:
    expected = {str(q.id): {"claims_correct", "quotes_faithful"} for q in HOLDOUT}
    expected.update({key: {key} for key in RESPONSE_CASES})
    if len(rows) != len(expected) or {r["id"] for r in rows} != set(expected):
        raise ValueError("Missing or duplicate review cases")
    questions = {case_id: query for case_id, query, _ in prompts()}
    summary = {}
    for row in rows:
        if questions[row["id"]] != row["query"]:
            raise ValueError("Review question differs from frozen prompt")
        grades = row["review"]
        if set(grades) != expected[row["id"]] or not all(
            isinstance(v, bool) for v in grades.values()
        ):
            raise ValueError(f"Complete the boolean review fields for {row['id']}")
        for metric, passed in grades.items():
            counts = summary.setdefault(metric, {"passed": 0, "total": 0})
            counts["total"] += 1
            counts["passed"] += int(passed)
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Score a reviewed holdout report offline"
    )
    parser.add_argument("report", type=Path)
    data = json.loads(parser.parse_args().report.read_text(encoding="utf-8"))
    if data["label_version"] != HOLDOUT_VERSION or not data["checks_passed"]:
        parser.error("Use a successful run of the current holdout version")
    print(json.dumps(score_reviews(data["answers"]), indent=2))
