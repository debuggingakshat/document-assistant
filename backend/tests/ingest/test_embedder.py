from unittest.mock import Mock

import pytest
from google.genai.errors import APIError

from ingest import embedder


@pytest.fixture
def provider(monkeypatch):
    client = Mock()
    sleep = Mock()
    monkeypatch.setattr(embedder.genai, "Client", Mock(return_value=client))
    monkeypatch.setattr(embedder.time, "sleep", sleep)
    return embedder.GoogleEmbedder(api_key="offline"), client.models.embed_content, sleep


@pytest.mark.parametrize(
    ("error", "expected"),
    [(TypeError(), TypeError), (APIError(400, {"message": "private"}), RuntimeError)],
)
def test_permanent_errors_propagate_immediately(provider, error, expected):
    model, request, sleep = provider
    request.side_effect = error
    with pytest.raises(expected) as failure:
        model.embed_text("test")
    assert "private" not in str(failure.value)
    request.assert_called_once()
    sleep.assert_not_called()


@pytest.mark.parametrize("code", [429, 503])
def test_transient_errors_only_sleep_between_attempts(provider, code):
    model, request, sleep = provider
    request.side_effect = APIError(code, {})
    with pytest.raises(RuntimeError):
        model.embed_batch(["test"], max_retries=2)
    assert request.call_count == 2
    sleep.assert_called_once_with(10)


def test_retry_delay_does_not_retire_a_key(provider):
    model, request, sleep = provider
    request.side_effect = [
        APIError(429, {"retryDelay": "5s"}),
        Mock(embeddings=[Mock(values=[0.5])]),
    ]
    assert model.embed_text("test") == [0.5]
    assert model.active_keys == ["offline"]
    sleep.assert_called_once_with(10)


def test_daily_quota_stops_without_waiting(provider):
    model, request, sleep = provider
    request.side_effect = APIError(429, {"quota": "EmbedContentRequestsPerDay"})
    with pytest.raises(RuntimeError, match="exhausted"):
        model.embed_text("test")
    assert not model.active_keys
    sleep.assert_not_called()


def test_daily_quota_uses_remaining_embedding_key(monkeypatch):
    first, second = Mock(), Mock()
    first.models.embed_content.side_effect = APIError(
        429, {"quota": "EmbedContentRequestsPerDay"}
    )
    second.models.embed_content.return_value = Mock(embeddings=[Mock(values=[0.5])])
    monkeypatch.setattr(embedder.genai, "Client", Mock(side_effect=[first, second]))
    monkeypatch.setattr(embedder.time, "sleep", Mock())
    model = embedder.GoogleEmbedder(api_key="primary,secondary")
    assert model.embed_text("test") == [0.5]
    assert model.active_keys == ["secondary"]
    first.models.embed_content.assert_called_once()
    second.models.embed_content.assert_called_once()
