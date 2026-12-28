"""Exercise bounded comparison corrections through the actual agent tool loop."""

import asyncio
from unittest.mock import Mock

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.assistant.agent import DocumentAgentDeps, create_document_agent
from app.chat import orchestrator as chat
from app.grounding.validator import GroundingValidator
from tests.chat.test_agent_contract import source

QUESTION = "Compare capital expenditures and purchase commitments for Apple and NVIDIA."


def draft(rows):
    return {
        "answer": [
            {"text": row.text, "citation_ids": [i]} for i, row in enumerate(rows, 1)
        ],
        "citations": [
            {
                "chunk_id": str(row.chunk_id),
                "ticker": row.ticker,
                "fiscal_year": row.fiscal_year,
                "snippet": row.text,
                "citation_id": i,
            }
            for i, row in enumerate(rows, 1)
        ],
        "has_sufficient_evidence": len(rows) == 2,
    }


@pytest.mark.anyio
async def test_partial_gets_only_one_targeted_search():
    apple = source("Apple reported capital expenditures and purchase commitments.")
    nvidia = source("NVIDIA reported capital expenditures and purchase commitments.")
    nvidia.ticker = "NVDA"
    retrieval = Mock()
    retrieval.retrieve.return_value = [nvidia]
    deps = DocumentAgentDeps(retriever=retrieval, initial_passages=[apple])
    offered = []

    def reply(messages, info):
        offered.append({t.name for t in info.function_tools})
        if len(offered) == 2:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "search_filings",
                        {"query": "purchase obligations", "ticker": "NVDA"},
                    )
                    for _ in range(2)
                ]
            )
        rows = [apple] if len(offered) == 1 else [apple, nvidia]
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, draft(rows))]
        )

    result, model = await chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    answer, check, _ = chat._prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert offered[1:] == [{"search_filings"}, set()]
    retrieval.retrieve.assert_called_once()
    assert check.is_valid and answer.has_sufficient_evidence
    assert len(answer.citations) == 2


@pytest.mark.anyio
async def test_correction_deadline_preserves_only_grounded_partial(monkeypatch):
    apple = source("Apple reported capital expenditures and purchase commitments.")
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[apple])
    logger = Mock()
    monkeypatch.setattr(chat, "logger", logger)
    monkeypatch.setattr(chat, "PRIMARY_DEADLINE", 0.2)
    monkeypatch.setattr(chat, "MODEL_DEADLINE", 0.5)
    build = Mock()
    monkeypatch.setattr(chat, "create_document_agent", build)

    async def reply(messages, info):
        if deps.correction_prompt:
            await asyncio.sleep(5)
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, draft([apple]))]
        )

    result, model = await chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    build.assert_not_called()
    answer, check, _ = chat._prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert check.is_valid and not answer.has_sufficient_evidence
    assert "Partial coverage" in answer.answer and "NVDA" in answer.answer
    assert answer.citations[0].chunk_id == apple.chunk_id
    timings = {c.args[0]: c.kwargs for c in logger.info.call_args_list}
    assert timings["model_attempt_timing"]["stage"] == "correction"
    assert timings["agent_timing"]["remaining_ms"] > 0
    assert QUESTION not in str(logger.mock_calls) and apple.text not in str(
        logger.mock_calls
    )


@pytest.mark.anyio
@pytest.mark.parametrize("invalid", [True, False])
async def test_recovery_never_uses_invalid_or_uncited_draft(invalid):
    apple = source("Apple reported capital expenditures and purchase commitments.")
    deps = DocumentAgentDeps(
        retriever=Mock(), initial_passages=[apple], question=QUESTION
    )

    def reply(messages, info):
        data = draft([apple])
        if invalid:
            data["citations"][0]["ticker"] = "NVDA"
        else:
            data["citations"] = []
            data["answer"] = [{"text": "I cannot verify this.", "citation_ids": []}]
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, data)])

    await create_document_agent(model=FunctionModel(reply)).run(QUESTION, deps=deps)
    assert deps.verified_partial is None


@pytest.mark.anyio
@pytest.mark.parametrize("status", [503, 429, 403, 400, None])
async def test_correction_failure_preserves_only_safe_results(status, monkeypatch):
    from pydantic_ai.exceptions import ModelHTTPError
    from pydantic_ai.usage import RequestUsage

    apple = source("Apple reported capital expenditures and purchase commitments.")
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[apple])
    build = Mock()
    monkeypatch.setattr(chat, "create_document_agent", build)
    calls = []

    def reply(messages, info):
        calls.append(1)
        if deps.correction_prompt and status:
            raise ModelHTTPError(status, "mock", {})
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, draft([apple]))],
            usage=RequestUsage(input_tokens=40_000 if len(calls) == 1 else 60_001),
        )

    run = chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    if status in (403, 400):
        with pytest.raises(ModelHTTPError):
            await run
    else:
        result, model = await run
        answer, check, _ = chat._prepare_answer(
            result.output, GroundingValidator(), deps, True, model, None
        )
        assert check.is_valid and not answer.has_sufficient_evidence
        assert "Partial coverage" in answer.answer
        assert answer.citations[0].chunk_id == apple.chunk_id
    assert len(calls) == 2
    build.assert_not_called()


def test_followup_keeps_whole_new_records_only():
    apple = source("Original passage")
    other = source("New filing evidence")
    oversized = source("risk " * 5000)
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[apple])
    text = deps.search_result([apple, oversized, other, other])
    assert "Original passage" not in text and "risk " not in text
    assert text.count("New filing evidence") == 1
    assert deps.all_retrieved_passages == [apple, other]
    assert "New filing evidence" not in deps.search_result([other])


@pytest.mark.anyio
async def test_high_usage_reserves_the_final_request_for_synthesis():
    from pydantic_ai.usage import RequestUsage

    apple = source("Apple reported capital expenditures and purchase commitments.")
    retrieval = Mock()
    retrieval.retrieve.return_value = [apple]
    deps = DocumentAgentDeps(retriever=retrieval, initial_passages=[apple])
    offered = []

    def reply(messages, info):
        offered.append({t.name for t in info.function_tools})
        if len(offered) == 1:
            return ModelResponse(
                parts=[ToolCallPart("search_filings", {"query": "commitments"})],
                usage=RequestUsage(input_tokens=45_000),
            )
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, draft([apple]))]
        )

    await chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    assert offered[0] == {"search_filings"}
    assert not any(offered[1:])
    retrieval.retrieve.assert_called_once()


@pytest.mark.anyio
async def test_unexpected_correction_preserves_grounded_subset():
    from pydantic_ai.exceptions import UnexpectedModelBehavior

    apple = source("Apple reported capital expenditures and purchase commitments.")
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[apple])

    def reply(messages, info):
        if deps.correction_prompt:
            raise UnexpectedModelBehavior("malformed correction")
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, draft([apple]))]
        )

    result, model = await chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    answer, check, _ = chat._prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert check.is_valid and "Partial coverage" in answer.answer
    assert not answer.has_sufficient_evidence and len(answer.citations) == 1


@pytest.mark.anyio
async def test_invalid_corrected_figure_does_not_replace_valid_subset():
    apple = source("Apple reported capital expenditures and purchase commitments.")
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[apple])

    def reply(messages, info):
        data = draft([apple])
        if deps.correction_prompt:
            data["answer"][0]["text"] = (
                "Apple reported capital expenditures of $999 billion."
            )
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, data)])

    result, model = await chat._run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)), QUESTION, deps
    )
    assert "999" in result.output.answer
    answer, check, _ = chat._prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert (
        check.is_valid
        and "999" not in answer.answer
        and "Partial coverage" in answer.answer
    )
    assert len(answer.citations) == 1 and not answer.has_sufficient_evidence
    deps.all_retrieved_passages.clear()
    rejected, check, _ = chat._prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert not check.is_valid and not rejected.citations
