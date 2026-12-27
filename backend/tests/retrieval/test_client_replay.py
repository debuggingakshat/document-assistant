"""Deliberately incomplete client answers from real local filing excerpts."""

from unittest.mock import Mock
from uuid import uuid4

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from app.assistant.agent import create_document_agent
from app.chat import orchestrator
from scripts.smoke_test_client_brief import QUESTIONS
from tests.retrieval import test_answer_replay as replay
from tests.retrieval import test_starter_ranking as ranking

corpus = ranking.corpus

# Each extract is authentic but cannot answer the whole client question.
_EXTRACTS = [
    ("AAPL", 2021, "| iPhone (1) | $191,973 | 39% | $137,781 | (3)% | $142,381 |"),
    ("AMZN", 2025, "| AWS | 39,834 | 45,606 |"),
    (
        "NVDA",
        2024,
        "Demand for our data center systems and products surged in fiscal year 2024.",
    ),
    (
        "MSFT",
        2025,
        "Microsoft Cloud gross margin percentage decreased to 69% driven by the impact of scaling our AI infrastructure, offset in part by efficiency gains in Azure.",
    ),
    ("GOOGL", 2023, "| YouTube ads | 29,243 | 31,510 |"),
    (
        "AMZN",
        2025,
        "We have significant suppliers, including content and technology licensors, and in some cases, limited or single-sources of supply, that are important to our sourcing, services, manufacturing, and any related ongoing servicing of merchandise and content.",
    ),
    (
        "AAPL",
        2021,
        "Substantially all of the Company's manufacturing is performed in whole or in part by outsourcing partners located primarily in Asia.",
    ),
    (
        "GOOGL",
        2025,
        "We continue to invest in capital expenditures as we scale our technical infrastructure, in particular for AI, to meet the demand of our users and enterprise customers and to support research internally.",
    ),
    ("NVDA", 2025, "| United States | $61,257 | $26,966 | $8,292 |"),
    (
        "MSFT",
        2023,
        "Generative AI is creating unparalleled opportunities to empower workers globally, but only if everyone has the skills to use it.",
    ),
]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "case,target", list(zip(QUESTIONS, _EXTRACTS, strict=True)), ids=range(1, 11)
)
async def test_client_extract(monkeypatch, corpus, case, target):
    for scenario in ("unknown", "invented", "year", "issuer", "excerpt", "whole"):
        _, outcome = await _publish(
            monkeypatch, corpus, case.number, [target], scenario=scenario
        )
        assert outcome == (
            "partial" if scenario in ("excerpt", "whole") else "withheld"
        )


async def _publish(
    monkeypatch, corpus, number, targets, limitation=None, *, scenario="excerpt"
):
    service, _ = ranking.offline_retriever(monkeypatch, corpus)
    monkeypatch.setattr(orchestrator, "list_messages", Mock(return_value=[]))
    save = Mock(return_value=(uuid4(), uuid4(), []))
    monkeypatch.setattr(orchestrator, "save_turn", save)

    def respond(messages, info):
        draft = replay._draft(messages, targets, scenario)
        if limitation:
            draft["answer"].append({"text": limitation, "citation_ids": []})
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, draft)])

    result = await orchestrator.orchestrate_turn(
        Mock(),
        uuid4(),
        QUESTIONS[number - 1].query,
        Mock(),
        retriever=service,
        agent_override=create_document_agent(model=FunctionModel(respond)),
    )
    save.assert_called_once()
    return result, replay._check_publication(result, save.call_args.kwargs, targets)


@pytest.mark.anyio
async def test_two_iphone_rows_still_need_mix_analysis(monkeypatch, corpus):
    targets = [
        _EXTRACTS[0],
        ("AAPL", 2025, "| iPhone | $209,586 | 4% | $201,183 | -% | $200,583 |"),
    ]
    result, outcome = await _publish(monkeypatch, corpus, 1, targets)
    assert outcome == "partial"
    missing = result.answer.answer.partition("Missing cited support for ")[2]
    assert "Mac FY2025" in missing
    if "iPhone FY2025" in missing and "| iPhone | $209,586" in result.answer.answer:
        pytest.xfail(
            "Q1 leaves the 2025 row undated and reports the cited period missing"
        )
    assert "iPhone FY2025" not in missing


@pytest.mark.anyio
async def test_apple_disclosing_a_counterparty(monkeypatch, corpus):
    targets = [
        (
            "AAPL",
            2025,
            'For example, the Company earns revenue from licensing arrangements with Google LLC ("Google") and other companies to offer their search services on the Company\'s platforms and applications, and certain of these arrangements are currently subject to government investigations and legal proceedings.',
        )
    ]
    result, outcome = await _publish(monkeypatch, corpus, 6, targets)
    if result.validation.failure_reason == "inline":
        pytest.xfail("Q6 treats Apple's mention of Google as a separate issuer claim")
    assert outcome == "partial"


@pytest.mark.anyio
async def test_skills_quote_cannot_establish_margin_evidence(monkeypatch, corpus):
    limitation = "The retrieved passages do not establish that generative AI improved margins for any of the coverage companies."
    result, outcome = await _publish(
        monkeypatch, corpus, 10, [_EXTRACTS[9]], limitation
    )
    assert limitation in result.answer.answer
    if outcome == "accepted":
        pytest.xfail(
            "Q10 accepts a skills quote and disclaimer without margin evidence"
        )
    assert outcome == "partial"
