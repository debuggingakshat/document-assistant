import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic_ai.exceptions import ModelHTTPError

from app.api.chat import _stream_error
from app.assistant import model
from app.chat import orchestrator as chat


def agent(*responses):
    return Mock(
        model=Mock(model_name="gemini-3.8-flash"), run=AsyncMock(side_effect=responses)
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("code", "category"),
    [
        (400, "rejected"),
        (401, "configuration"),
        (403, "configuration"),
        (429, "quota"),
        (404, "unavailable"),
        (503, "temporarily"),
    ],
)
async def test_exhaustion(monkeypatch, code, category):
    error = ModelHTTPError(
        code,
        "test",
        "private provider text",
        headers={"Retry-After": "0"} if code == 503 else {},
    )
    primary = agent(error)
    backup = agent(error)
    build = Mock(return_value=backup)
    monkeypatch.setattr(chat, "create_document_agent", build)
    monkeypatch.setattr(chat, "get_llm_model", Mock())
    monkeypatch.setattr(chat, "get_gemini_api_keys", lambda: ["first", "second"])
    with pytest.raises(ModelHTTPError) as caught:
        await chat._run_agent_with_failover(primary, "test", Mock())
    assert build.call_count == backup.run.await_count == int(code in {404, 503})
    assert primary.run.await_count == 1
    assert category in _stream_error(caught.value)
    assert "private" not in _stream_error(caught.value)


@pytest.mark.anyio
@pytest.mark.parametrize("delay", ["2", "60", "invalid"])
async def test_cooldown(monkeypatch, delay):
    sleep = AsyncMock()
    monkeypatch.setattr(chat.asyncio, "sleep", sleep)
    primary = agent(ModelHTTPError(429, "test", headers={"Retry-After": delay}), "ok")
    run = chat._run_agent_with_failover(primary, "test", Mock())
    if delay == "2":
        assert await run == ("ok", "gemini-3.8-flash")
        sleep.assert_awaited_once_with(2)
    else:
        with pytest.raises(ModelHTTPError):
            await run
        sleep.assert_not_called()


@pytest.mark.anyio
async def test_deadline_and_local_errors(monkeypatch):
    monkeypatch.setattr(chat, "MODEL_DEADLINE", 0.01)
    primary = agent()

    async def stall(*args, **kwargs):
        await asyncio.sleep(1)

    primary.run.side_effect = stall
    with pytest.raises(TimeoutError):
        await chat._run_agent_with_failover(primary, "test", Mock())
    primary.run.side_effect = RuntimeError("local")
    with pytest.raises(RuntimeError, match="local"):
        await chat._run_agent_with_failover(primary, "test", Mock())


def test_selection_and_config(monkeypatch):
    monkeypatch.setattr(model, "get_gemini_api_keys", list)
    with pytest.raises(model.ModelConfigurationError):
        model.get_llm_model()
    with pytest.raises(model.ModelConfigurationError):
        model.get_llm_model("not-a-model", "placeholder")
    provider = Mock()
    monkeypatch.setattr(model, "GoogleProvider", provider)
    monkeypatch.setattr(model, "GoogleModel", Mock())
    model.get_llm_model("gemini-2.5-flash", "placeholder")
    assert model.GoogleModel.call_args.args[0] == "gemini-3.5-flash-lite"
    assert provider.call_args.kwargs["retry_options"].attempts == 1


@pytest.mark.anyio
async def test_provider_retry_info_and_actual_endpoint(monkeypatch):
    sleep = AsyncMock()
    monkeypatch.setattr(chat.asyncio, "sleep", sleep)
    primary = agent(
        ModelHTTPError(429, "test", {"error": {"details": [{"retryDelay": "1.5s"}]}}),
        Mock(response=Mock(model_name="gemini-3.5-flash-lite")),
    )
    _, actual = await chat._run_agent_with_failover(primary, "test", Mock())
    assert actual == "gemini-3.5-flash-lite"
    sleep.assert_awaited_once_with(1.5)


@pytest.mark.anyio
async def test_stalled_primary_leaves_time_for_backup(monkeypatch):
    monkeypatch.setattr(chat, "PRIMARY_DEADLINE", 0.02)
    monkeypatch.setattr(chat, "MODEL_DEADLINE", 0.3)
    primary, backup = agent(), agent("recovered")
    monkeypatch.setattr(chat, "create_document_agent", Mock(return_value=backup))
    monkeypatch.setattr(chat, "get_llm_model", Mock())
    monkeypatch.setattr(chat, "get_gemini_api_keys", lambda: ["first", "second"])

    async def stall(*args, **kwargs):
        # A stalled SDK request has no response usage.
        await asyncio.sleep(1)

    primary.run.side_effect = stall
    result, actual = await chat._run_agent_with_failover(primary, "test", Mock())
    assert result == "recovered"
    assert actual == "gemini-3.5-flash-lite"
    assert backup.run.call_args.kwargs["usage"] is primary.run.call_args.kwargs["usage"]
    assert backup.run.call_args.kwargs["usage"].requests == 1
    assert primary.run.await_count == backup.run.await_count == 1


@pytest.mark.anyio
async def test_backup_cannot_outlive_turn_or_retry_again(monkeypatch):
    monkeypatch.setattr(chat, "PRIMARY_DEADLINE", 0.01)
    monkeypatch.setattr(chat, "MODEL_DEADLINE", 0.08)
    primary, backup = agent(), agent()
    build = Mock(return_value=backup)
    monkeypatch.setattr(chat, "create_document_agent", build)
    monkeypatch.setattr(chat, "get_llm_model", Mock())
    monkeypatch.setattr(chat, "get_gemini_api_keys", lambda: ["first", "second"])

    async def stall(*args, **kwargs):
        await asyncio.sleep(1)

    primary.run.side_effect = backup.run.side_effect = stall
    with pytest.raises(TimeoutError):
        await chat._run_agent_with_failover(primary, "test", Mock())
    assert build.call_count == primary.run.await_count == backup.run.await_count == 1


@pytest.mark.anyio
async def test_no_timeout_retry_after_request_budget(monkeypatch):
    monkeypatch.setattr(chat, "PRIMARY_DEADLINE", 0.01)
    primary = agent()
    build = Mock()
    monkeypatch.setattr(chat, "create_document_agent", build)

    async def stall(*args, **kwargs):
        kwargs["usage"].requests = chat.TURN_REQUEST_LIMIT
        await asyncio.sleep(1)

    primary.run.side_effect = stall
    with pytest.raises(TimeoutError):
        await chat._run_agent_with_failover(primary, "test", Mock())
    build.assert_not_called()
