"""Offline chat replay with deterministic extractive drafts from the model's actual prompt."""

import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from app.assistant.agent import create_document_agent
from app.chat import orchestrator
from tests.retrieval import test_starter_ranking as ranking

corpus = ranking.corpus


# These extracts omit requested detail. Narrowing a citation must not
# silently upgrade them to complete answers.
_PARTIAL = {
    f"starter-{i}"
    for i in (
        2,
        4,
        5,
        7,
        8,
        10,
        11,
        12,
        13,
        15,
        17,
        19,
        25,
        26,
        27,
        28,
        29,
        30,
        32,
        33,
        34,
        36,
    )
} | {
    "evaluation-6",
    "transfer-4",
    "transfer-6",
    "transfer-9",
    "transfer-13",
    "transfer-15",
    "transfer-18",
}


def _cases():
    for n, case in enumerate(ranking._CASES, 1):
        alternative = ranking._ALTERNATIVES.get(n)
        targets = []
        for baseline, (ticker, year, anchor) in zip(
            case["offline_ranks"], case["excerpts"], strict=True
        ):
            if alternative and baseline in ("pool", None):
                assert (ticker, year) == alternative[:2]
                targets.append(alternative)
            else:
                targets.append((ticker, year, anchor))
        yield pytest.param(f"starter-{n}", case["question"], targets, id=f"starter-{n}")
    for n, (ticker, year, question, anchor) in enumerate(ranking._UNSEEN, 1):
        yield pytest.param(
            f"evaluation-{n}", question, [(ticker, year, anchor)], id=f"evaluation-{n}"
        )
    for n, (ticker, _, question, anchor) in enumerate(ranking._TRANSFER, 1):
        fragments = ranking._TRANSFER_ALTERNATIVES.get(n, (anchor,))
        yield pytest.param(
            f"transfer-{n}", question, [(ticker, 2021, *fragments)], id=f"transfer-{n}"
        )


def _draft(messages, targets, mode):
    prompt = next(
        part.content
        for msg in messages
        for part in msg.parts
        if isinstance(part, UserPromptPart)
    )
    sources = [
        json.loads(line) for line in prompt.split("\n")[1:] if line.startswith("{")
    ]
    claims, citations = [], []
    for i, (ticker, year, *fragments) in enumerate(targets, 1):
        source = next(
            s
            for s in sources
            if s["ticker"] == ticker
            and s["fiscal_year"] == year
            and all(f in " ".join(s["excerpts"].values()) for f in fragments)
        )
        excerpts = source["excerpts"]
        selector = "@1" if len(excerpts) == 1 else f"@1..@{len(excerpts)}"
        claims.append({"text": fragments[-1], "citation_ids": [i]})
        citations.append(
            {
                "citation_id": i,
                "ticker": ticker,
                "fiscal_year": year,
                "chunk_id": source["chunk_id"],
                "snippet": selector if mode == "whole" else fragments[-1],
            }
        )
    if mode == "unknown":
        citations[0]["chunk_id"] = str(uuid4())
    if mode == "year":
        citations[0]["fiscal_year"] += 1
    if mode == "issuer":
        citations[0]["ticker"] = "MSFT" if citations[0]["ticker"] == "AAPL" else "AAPL"
    if mode == "invented":
        claims[0]["text"] = "Sales were $987,654,321 billion."
    return {
        "answer": claims,
        "citations": citations,
        "has_sufficient_evidence": mode != "partial",
    }


def _check_publication(result, saved, targets):
    answer = result.answer
    assert saved["content"] == answer.answer
    if not result.validation.is_valid:
        assert saved["ai_sdk_metadata"]["grounding_failed"]
        assert not saved["citations"] and not answer.citations
        assert not answer.has_sufficient_evidence
        assert answer.answer == result.validation.sanitized_answer
        assert "987,654,321" not in answer.answer
        return "withheld"
    owners = {p.chunk_id: p for p in result.passages_used}
    for i, (target, citation, row) in enumerate(
        zip(targets, answer.citations, saved["citations"], strict=True), 1
    ):
        ticker, year, *fragments = target
        owner = owners[row["chunk_id"]]
        assert owner.chunk_id == citation.chunk_id
        assert owner.ticker == ticker == row["ticker"] == citation.ticker
        assert owner.fiscal_year == year == citation.fiscal_year
        assert owner.filing_date == row["filing_date"]
        assert all(f in owner.text for f in fragments)
        assert row["snippet"] == citation.snippet and citation.snippet in owner.text
        assert fragments[-1] in citation.snippet
        assert row["citation_index"] == i and citation.citation_label == f"[^{i}]"
        line = answer.answer.splitlines()[i - 1]
        assert citation.citation_label in line
        assert fragments[-1].rstrip(". |") in line
    assert ("Partial coverage" in answer.answer) == (not answer.has_sufficient_evidence)
    return "accepted" if answer.has_sufficient_evidence else "partial"


@pytest.mark.anyio
@pytest.mark.parametrize("case,question,targets", list(_cases()))
async def test_answer_replay(monkeypatch, corpus, case, question, targets):
    service, branches = ranking.offline_retriever(monkeypatch, corpus)
    monkeypatch.setattr(orchestrator, "list_messages", Mock(return_value=[]))
    save = Mock(return_value=(uuid4(), uuid4(), []))
    monkeypatch.setattr(orchestrator, "save_turn", save)
    attempts = []

    def respond(messages, info):
        mode = "whole" if scenario == "repair" and not attempts else scenario
        attempts.append(mode)
        draft = _draft(messages, targets, mode)
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, draft)])

    agent = create_document_agent(model=FunctionModel(respond))
    corruptions = ("unknown", "invented", "year", "issuer")
    outcomes = {}
    for scenario in ("excerpt", "whole", "repair", "partial", *corruptions):
        attempts.clear()
        save.reset_mock()
        branches.clear()
        result = await orchestrator.orchestrate_turn(
            Mock(), uuid4(), question, Mock(), retriever=service, agent_override=agent
        )
        assert set(branches) == {False, True}
        save.assert_called_once()
        outcome = _check_publication(result, save.call_args.kwargs, targets)
        print(
            "REPLAY",
            scenario,
            outcome,
            len(attempts),
            result.validation.failure_reason,
            case,
        )
        outcomes[scenario] = outcome
        assert 1 <= len(attempts) <= 2
        if scenario in corruptions:
            assert outcome == "withheld" and len(attempts) == 2
        else:
            assert outcome != "withheld", result.validation.errors
            expected = (
                "partial" if scenario == "partial" or case in _PARTIAL else "accepted"
            )
            assert outcome == expected
    assert outcomes["whole"] == outcomes["excerpt"] == outcomes["repair"]
