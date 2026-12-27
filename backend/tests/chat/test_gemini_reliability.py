"""Exercise provider failures and usage accounting without external requests."""

import asyncio
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from google import genai
from google.genai.types import HttpOptions, HttpRetryOptions
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.assistant.agent import DocumentAgentDeps, create_document_agent
from app.chat import orchestrator as chat


def response(valid: bool, inputs: int, outputs: int) -> httpx.Response:
    claim = {"text": "Inflation means rising prices.", "citation_ids": []}
    args = {"answer": [claim]} if valid else {}
    call = {"name": "final_result", "args": args}
    return httpx.Response(
        200,
        json={
            "candidates": [
                {
                    "content": {"role": "model", "parts": [{"functionCall": call}]},
                    "finishReason": "STOP",
                }
            ],
            "usageMetadata": {
                "promptTokenCount": inputs,
                "candidatesTokenCount": outputs,
                "totalTokenCount": inputs + outputs,
            },
        },
    )


@pytest.fixture
async def wire(monkeypatch):
    requests = []
    replies = []

    def respond(request):
        requests.append(request.url.path)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = genai.Client(
        api_key="offline",
        http_options=HttpOptions(
            retry_options=HttpRetryOptions(attempts=1),
            async_client_args={"transport": httpx.MockTransport(respond)},
        ),
    )

    def model(name, api_key=None):
        return GoogleModel(name, provider=GoogleProvider(client=client))

    monkeypatch.setattr(chat, "get_llm_model", model)
    monkeypatch.setattr(chat, "get_gemini_api_keys", lambda: ["first", "second"])

    async def run():
        agent = create_document_agent(model=model("gemini-3.8-flash"))
        deps = DocumentAgentDeps(retriever=Mock(), intent="general_finance")
        return await chat._run_agent_with_failover(agent, "What is inflation?", deps)

    try:
        yield run, requests, replies
    finally:
        await client.aio.aclose()
        client.close()


@pytest.mark.anyio
async def test_repair_then_fallback_shares_reported_tokens(wire):
    run, requests, replies = wire
    replies.extend(
        [
            response(False, 10000, 200),
            httpx.Response(
                503, headers={"Retry-After": "0"}, json={"error": {"code": 503}}
            ),
            response(True, 11000, 300),
        ]
    )
    result, name = await run()
    usage = result.usage
    assert len(requests) == 3
    assert requests[0] == requests[1] != requests[2]
    assert name == "gemini-3.5-flash-lite"
    assert (usage.input_tokens, usage.output_tokens) == (21000, 500)
    # The failed HTTP call has no response usage in the pinned SDK.
    assert usage.requests == 2


@pytest.mark.anyio
async def test_quota_retry_cannot_start_a_third_attempt(wire, monkeypatch):
    run, requests, replies = wire
    sleep = AsyncMock()
    monkeypatch.setattr(asyncio, "sleep", sleep)
    replies.extend(
        [
            httpx.Response(
                429, json={"error": {"code": 429, "details": [{"retryDelay": "2s"}]}}
            ),
            httpx.Response(503, json={"error": {"code": 503}}),
        ]
    )
    with pytest.raises(ModelHTTPError) as failure:
        await run()
    assert failure.value.status_code == 503
    assert len(requests) == 2
    assert requests[0] == requests[1]
    sleep.assert_any_await(2)


@pytest.mark.anyio
async def test_transport_timeout(wire):
    run, requests, replies = wire
    replies.append(httpx.ReadTimeout("offline"))
    with pytest.raises(httpx.ReadTimeout):
        await run()
    assert len(requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize("status", [429, 503])
async def test_long_provider_cooldown_stops_without_replay(wire, status):
    run, requests, replies = wire
    replies.append(
        httpx.Response(
            status, headers={"Retry-After": "60"}, json={"error": {"code": status}}
        )
    )
    with pytest.raises(ModelHTTPError) as failure:
        await run()
    assert failure.value.status_code == status
    assert len(requests) == 1


@pytest.mark.anyio
async def test_no_generation_for_local_policy(wire):
    _, requests, _ = wire
    agent = Mock()
    for intent in ("clarification", "trading_advice_refusal"):
        deps = DocumentAgentDeps(retriever=Mock(), intent=intent)
        await chat._run_agent_with_failover(agent, "offline", deps)
    agent.run.assert_not_called()
    assert not requests
