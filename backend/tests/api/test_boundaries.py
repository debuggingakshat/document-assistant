import logging
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded

from app.api.chat import ChatStreamRequest, CreateThreadRequest
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.chat.orchestrator import _run_agent_with_failover
from app.config import Settings
from app.logging import _safe_record
from app.main import app
from ingest.embedder import GoogleEmbedder

client = TestClient(app)
secret = "private-canary"
origin = "http://localhost:5173"


@pytest.fixture
def owner():
    user = AuthenticatedUser(id=uuid4(), email="user@example.org")
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        with (
            patch("app.api.chat.get_service_role_client"),
            patch(
                "app.api.chat.chats.get_thread", return_value={"user_id": str(user.id), "updated_at":"2026-01-01T00:00:00Z"}
            ),
        ):
            yield
    finally:
        app.dependency_overrides.pop(get_current_user)


def test_model_and_title_limits():
    for model in (None, "gemini-2.5-flash", "gemini-3-flash-preview"):
        ChatStreamRequest(threadId=uuid4(), model=model)
    with pytest.raises(ValidationError):
        ChatStreamRequest(threadId=uuid4(), model=secret)
    CreateThreadRequest(title="a" * 500)
    with pytest.raises(ValidationError):
        CreateThreadRequest(title="a" * 501)


@pytest.mark.parametrize(
    "message",
    [
        {"content": "a" * 16001},
        {"parts": [{"type": "text", "text": "b" * 8000}] * 2},
        {"parts": [{"type": "text", "text": 123}]},
    ],
)
def test_prompt_checked_before_edit(owner, message):
    with patch("app.api.chat.chats.list_messages") as history:
        response = client.post(
            "/chat/stream",
            json={
                "threadId": str(uuid4()),
                "editMessageId": str(uuid4()),
                "messages": [{"role": "user", **message}],
            },
        )
        assert response.status_code in (400, 413, 422)
        history.assert_not_called()


@pytest.mark.parametrize("chunked", [False, True])
def test_body_limit(owner, chunked):
    data = b" " * 131073
    response = client.post(
        "/threads",
        content=iter([data[:65000], data[65000:]]) if chunked else data,
        headers={"Origin": origin, "Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.headers["access-control-allow-origin"] == origin


def test_public_path_and_query_are_private(capfd):
    response = client.get(f"/shared/{secret}?token={secret}")
    assert response.status_code == 422
    assert secret not in response.text
    output = capfd.readouterr()
    assert secret not in output.out + output.err
    assert "/shared/{share_id}" in output.out


@pytest.mark.parametrize(
    ("site", "method", "header", "status"),
    [
        (origin, "POST", "authorization,content-type", 200),
        ("https://other.example", "POST", "authorization", 400),
        (origin, "PUT", "authorization", 400),
        (origin, "GET", "x-private", 400),
    ],
)
def test_preflight(site, method, header, status):
    response = client.options(
        "/threads",
        headers={
            "Origin": site,
            "Access-Control-Request-Method": method,
            "Access-Control-Request-Headers": header,
        },
    )
    assert response.status_code == status


def test_cors_rejects_wildcards():
    with pytest.raises(ValidationError):
        Settings(allowed_origins=["*"])


@pytest.mark.anyio
async def test_tool_limit_stops_failover():
    agent = Mock(run=AsyncMock(side_effect=UsageLimitExceeded(secret)))
    with (
        patch("app.chat.orchestrator.get_llm_model") as model,
        patch("app.chat.orchestrator.FALLBACK_MODELS", []),
        pytest.raises(UsageLimitExceeded),
    ):
        await _run_agent_with_failover(agent, secret, Mock())
    model.assert_not_called()
    limits = agent.run.call_args.kwargs["usage_limits"]
    assert limits.tool_calls_limit == 6
    assert limits.request_limit == 8


def test_embedding_failure_does_not_expose_key_or_provider_text(caplog):
    with patch("ingest.embedder.genai.Client") as factory:
        factory.return_value.models.embed_content.side_effect = RuntimeError(
            "401 " + secret
        )
        embedder = GoogleEmbedder(api_key="offline-ABCXYZ")
        with pytest.raises(RuntimeError) as failure:
            embedder.embed_text(secret)
    assert "ABCXYZ" not in caplog.text
    assert secret not in caplog.text + str(failure.value)


def test_sdk_and_server_logs_do_not_emit_private_urls_or_errors(capfd):
    handler = logging.StreamHandler()
    handler.addFilter(_safe_record)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        emit_logs()
    finally:
        root.removeHandler(handler)
    output = capfd.readouterr()
    assert secret not in output.out + output.err
    assert "google.genai.models reported WARNING" in output.err
    assert "RuntimeError" in output.err


def emit_logs():
    logging.getLogger("httpx").info("POST /shared/%s", secret)
    logging.getLogger("google.genai.models").warning("provider error %s", secret)
    logging.getLogger("uvicorn.access").info("GET /shared/%s", secret)
    try:
        raise RuntimeError(secret)
    except RuntimeError:
        logging.getLogger("uvicorn.error").exception("Exception in ASGI application")


@pytest.mark.anyio
async def test_fallback_reuses_turn_budget_and_hides_error(capfd):
    failure = ModelHTTPError(503, "primary", f"Bearer {secret} /shared/{secret}", headers={"retry-after": "0"})
    primary = Mock(run=AsyncMock(side_effect=failure))
    fallback = Mock(run=AsyncMock(return_value="answer"))
    with (
        patch("app.chat.orchestrator.get_llm_model"),
        patch("app.chat.orchestrator.create_document_agent", return_value=fallback),
    ):
        result, _ = await _run_agent_with_failover(primary, secret, Mock())
    assert result == "answer"
    for name in ("usage", "usage_limits"):
        assert primary.run.call_args.kwargs[name] is fallback.run.call_args.kwargs[name]
    assert secret not in capfd.readouterr().out


def test_stream_failure_is_safe_and_explicit(owner, capfd):
    async def fail(**kwargs):
        yield "2:[]\n"
        raise RuntimeError(secret)

    with patch("app.api.chat.stream_orchestrated_turn", side_effect=fail):
        response = client.post(
            "/chat/stream",
            json={
                "threadId": str(uuid4()),
                "messages": [{"role": "user", "content": secret}],
            },
        )
    assert response.status_code == 200
    assert "3:" in response.text and '"finishReason": "error"' in response.text
    assert secret not in response.text + capfd.readouterr().out


def test_edit_cannot_target_an_answer(owner):
    target = str(uuid4())
    with (
        patch(
            "app.api.chat.chats.list_messages",
            return_value=[{"id": target, "role": "assistant"}],
        ),
        patch("app.api.chat.chats.update_thread") as update,
    ):
        response = client.post(
            "/chat/stream",
            json={
                "threadId": str(uuid4()),
                "editMessageId": target,
                "messages": [{"role": "user", "content": "new prompt"}],
            },
        )
    assert response.status_code == 404
    update.assert_not_called()


@pytest.mark.anyio
@pytest.mark.parametrize("count", [1, 4, 7])
async def test_agent_checks_parallel_search_budget_before_retrieval(count):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import DocumentAgentDeps, create_document_agent

    def answer(messages, info):
        if len(messages) == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart("search_filings", {"query": secret, "top_n": 10})
                    for _ in range(count)
                ]
            )
        return ModelResponse(
            parts=[
                ToolCallPart(
                    info.output_tools[0].name,
                    {
                        "answer": [{"text": "Insufficient evidence", "citation_ids": []}],
                        "has_sufficient_evidence": False,
                    },
                )
            ]
        )

    agent = create_document_agent(model=FunctionModel(answer))
    retriever = Mock()
    retriever.retrieve.return_value = []
    deps = DocumentAgentDeps(retriever=retriever)
    with patch("app.chat.orchestrator.FALLBACK_MODELS", []):
        if count > 6:
            with pytest.raises(UsageLimitExceeded):
                await _run_agent_with_failover(agent, secret, deps)
            retriever.retrieve.assert_not_called()
        else:
            result, _ = await _run_agent_with_failover(agent, secret, deps)
            assert not result.output.has_sufficient_evidence
            assert retriever.retrieve.call_count == min(count, 2)
            for call in retriever.retrieve.call_args_list:
                assert call.kwargs["expand_neighbors"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("scenario", ["missing citations", "repeated searches"])
async def test_agent_finishes_within_budget(scenario):
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import DocumentAgentDeps, create_document_agent
    from app.retrieval.models import RetrievedPassage

    calls = []

    def answer(messages, info):
        if scenario == "missing citations" and calls:
            assert "A filing answer requires at least one verified citation." in str(
                messages
            )
        calls.append(len(info.function_tools))
        if scenario == "repeated searches" and info.function_tools:
            return ModelResponse(
                parts=[ToolCallPart("search_filings", {"query": "revenue"})]
            )
        draft = {
            "answer": [{"text": "I cannot confirm this from the retrieved passages.", "citation_ids": []}],
            "has_sufficient_evidence": False,
        }
        if scenario == "missing citations" and len(calls) == 1:
            draft = {"answer": [{"text": "Apple reported a record increase.", "citation_ids": []}]}
        return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, draft)])

    agent = create_document_agent(model=FunctionModel(answer))
    passage = RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker="AAPL",
        company_name="Apple",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=1,
        text="Sales",
        full_context_text="Sales",
        rrf_score=0.1,
    )
    retriever = Mock()
    retriever.retrieve.return_value = []
    deps = DocumentAgentDeps(retriever=retriever, initial_passages=[passage])
    with patch("app.chat.orchestrator.FALLBACK_MODELS", []):
        result, _ = await _run_agent_with_failover(agent, "Apple revenue?", deps)
    assert not result.output.has_sufficient_evidence
    assert calls[-1] == 0
    assert 2 <= len(calls) <= 3
    assert retriever.retrieve.call_count <= 2


@pytest.mark.anyio
async def test_fallback_keeps_evidence_from_prior_tool_calls():
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from app.assistant.agent import DocumentAgentDeps, create_document_agent
    from app.retrieval.models import RetrievedPassage

    prompts = []

    def respond(messages, info):
        prompts.append(str(messages))
        return ModelResponse(
            parts=[
                ToolCallPart(
                    info.output_tools[0].name,
                    {"answer": [{"text": "Cannot verify", "citation_ids": []}], "has_sufficient_evidence": False},
                )
            ]
        )

    agent = create_document_agent(model=FunctionModel(respond))
    passage = RetrievedPassage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        ticker="AAPL",
        company_name="Apple",
        fiscal_year=2024,
        filing_type="10-K",
        filing_date="2024-11-01",
        chunk_index=1,
        text="prior search result",
        full_context_text="prior search result",
        rrf_score=0.1,
    )
    deps = DocumentAgentDeps(
        retriever=Mock(),
        all_retrieved_passages=[passage],
        followup_searches=2,
        correction_prompt="Verify the exact excerpt.",
    )
    await agent.run("Apple revenue?", deps=deps)
    assert "prior search result" in prompts[0]
    assert "Verify the exact excerpt." in prompts[0]
