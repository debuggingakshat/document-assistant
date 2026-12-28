"""Exercise provider failures and usage accounting without external requests."""

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from google import genai
from google.genai.types import HttpOptions, HttpRetryOptions
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded
from pydantic_ai.models.google import GoogleModel
from pydantic_ai.providers.google import GoogleProvider

from app.api.chat import _stream_error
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
        assert (
            json.loads(request.content)["generationConfig"]["maxOutputTokens"] == 16_384
        )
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
    assert usage.requests == 3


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
    replies.extend([httpx.ReadTimeout("offline"), response(True, 900, 100)])
    result, name = await run()
    assert name == "gemini-3.5-flash-lite"
    assert len(requests) == result.usage.requests == 2
    assert requests[0] != requests[1]
    assert result.usage.total_tokens == 1000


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


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure",
    [
        httpx.ReadTimeout("offline"),
        httpx.Response(
            503, headers={"Retry-After": "0"}, json={"error": {"code": 503}}
        ),
        httpx.Response(
            429, headers={"Retry-After": "0"}, json={"error": {"code": 429}}
        ),
    ],
)
async def test_failed_request_spends_last_slot(wire, monkeypatch, failure):
    run, requests, replies = wire
    monkeypatch.setattr(chat, "TURN_REQUEST_LIMIT", 1)
    replies.extend([failure, response(True, 100, 10)])
    with pytest.raises((ModelHTTPError, httpx.TimeoutException)):
        await run()
    assert len(requests) == 1


@pytest.mark.anyio
async def test_backup_transport_timeout_stops(wire):
    run, requests, replies = wire
    replies.extend([httpx.ConnectTimeout("first"), httpx.ReadTimeout("second")])
    with pytest.raises(httpx.ReadTimeout) as failure:
        await run()
    assert _stream_error(failure.value) == _stream_error(TimeoutError())
    assert len(requests) == 2


@pytest.mark.anyio
async def test_token_budget_shared_with_repair_and_fallback(wire, monkeypatch):
    run, requests, replies = wire
    monkeypatch.setattr(chat, "TURN_TOKEN_LIMIT", 20_000)
    replies.extend(
        [
            response(False, 10000, 200),
            httpx.ReadTimeout("offline"),
            response(True, 9800, 1),
        ]
    )
    with pytest.raises(UsageLimitExceeded):
        await run()
    assert len(requests) == 3


@pytest.mark.anyio
async def test_over_budget_first_response_does_not_trigger_correction(wire):
    run, requests, replies = wire
    replies.append(response(False, 99_900, 101))
    with pytest.raises(UsageLimitExceeded):
        await run()
    assert len(requests) == 1


@pytest.mark.anyio
@pytest.mark.parametrize(
    "failure", [httpx.ConnectError, httpx.ReadError, httpx.RemoteProtocolError]
)
async def test_transient_connection_error_switches_once(wire, failure, monkeypatch):
    run, requests, replies = wire
    log = Mock()
    monkeypatch.setattr(chat, "logger", log)
    replies.extend([failure("private failure"), response(True, 900, 100)])
    result, name = await run()
    assert len(requests) == result.usage.requests == 2
    assert requests[0] != requests[1] and name == "gemini-3.5-flash-lite"
    event = next(
        c.kwargs
        for c in log.warning.call_args_list
        if c.args[0] == "model_recovery_decision"
    )
    assert event["action"] == "switch_model" and event["attempt"] == 1
    assert "private failure" not in str(log.mock_calls)


@pytest.mark.anyio
async def test_retry_after_exceeds_remaining_deadline(wire, monkeypatch):
    run, requests, replies = wire
    monkeypatch.setattr(chat, "MODEL_DEADLINE", 1)
    replies.append(
        httpx.Response(503, headers={"Retry-After": "4"}, json={"error": {"code": 503}})
    )
    with pytest.raises(ModelHTTPError):
        await run()
    assert len(requests) == 1
