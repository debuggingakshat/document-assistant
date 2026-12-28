import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from app.assistant.agent import DocumentAgentDeps, _resolve_draft, create_document_agent
from app.assistant.schemas import AnswerDraft, Claim
from app.chat.orchestrator import _prepare_answer, _run_agent_with_failover
from app.grounding.validator import GroundingValidator
from app.retrieval.models import RetrievedPassage


def table(metric, start, end):
    text = f"| In millions | 2024 | 2025 |\n|---|---|---|\n| {metric}         | {start} | {end} |"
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
        is_table=True,
        rrf_score=1,
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "metric",
    [
        "Total assets",
        "Research and development",
        "Net income",
        "Total liabilities",
        "Cash",
        "Inventories",
    ],
)
@pytest.mark.parametrize("amount", [90, 100, 125, 170, 500])
async def test_pipeline(metric, amount):
    p = table(metric, 100, amount)
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[p])

    def reply(messages, info):
        prompt = next(
            part.content
            for msg in messages
            for part in msg.parts
            if isinstance(part, UserPromptPart)
        )
        line = next(
            json.loads(row)
            for row in prompt.splitlines()
            if row.startswith('{"text":"Calculated ')
        )
        assert line["citation_ids"] == [10000]
        return ModelResponse(
            parts=[ToolCallPart(info.output_tools[0].name, {"answer": [line]})]
        )

    result, model = await _run_agent_with_failover(
        create_document_agent(model=FunctionModel(reply)),
        f"Calculate the change in Microsoft {metric} between 2024 and 2025.",
        deps,
    )
    answer, val, _ = _prepare_answer(
        result.output, GroundingValidator(), deps, True, model, None
    )
    assert (
        val.is_valid
        and answer.has_sufficient_evidence
        and f"{amount - 100:+} millions" in answer.answer
    )
    assert answer.citations[0].snippet == p.text and "[^1]" in answer.answer


@pytest.mark.parametrize("code", [9999, 10004, 19999, 20000, 20001, 2147483647])
@pytest.mark.parametrize("value", [0, 1, 2, 19, 99])
def test_unknown_ids_fail_closed(code, value):
    p = table("Total assets", 100, value)
    deps = DocumentAgentDeps(retriever=Mock(), initial_passages=[p])
    draft = AnswerDraft(
        answer=[
            Claim(
                text=f"Microsoft reported assets of {value} million.",
                citation_ids=[10000, code],
            )
        ]
    )
    out, check, _ = _prepare_answer(
        _resolve_draft(draft, deps), GroundingValidator(), deps, True, "m", None
    )
    assert not check.is_valid and not out.citations and not out.has_sufficient_evidence
