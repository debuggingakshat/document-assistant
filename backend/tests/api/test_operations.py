from unittest.mock import patch
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from structlog.contextvars import get_contextvars

from app.config import Settings
from app.main import app

client = TestClient(app)


@pytest.mark.parametrize(
    "origin",
    [
        "https://example.org:bad",
        "http://test:99999",
        "[broken]",
        "https://example.org?",
    ],
)
def test_invalid_origin(origin):
    with pytest.raises(ValidationError):
        Settings(allowed_origins=origin)


def test_health_is_local_and_readiness_checks_database():
    with patch("app.main.get_default_engine") as engine:
        for path in ("/health", "/healthz"):
            assert client.get(path).json() == {"status": "ok"}
        engine.assert_not_called()
        connection = engine.return_value.connect.return_value.__enter__.return_value
        connection.exec_driver_sql.return_value.scalar_one.return_value = 1
        assert client.get("/ready").json() == {"status": "ready"}
        engine.side_effect = TimeoutError("private-canary")
        failed = client.get("/ready")
        assert failed.status_code == 503
        assert failed.json() == {"status": "unavailable"}
        assert failed.headers["cache-control"] == "no-store"


def test_request_ids_are_local_and_follow_worker_logs():
    seen = []

    def probe():
        seen.append(get_contextvars()["request_id"])
        return True

    with patch("app.main._database_ready", probe):
        for _ in range(2):
            response = client.get(
                "/ready",
                headers={"X-Request-ID": "external", "Origin": "http://localhost:5173"},
            )
            assert UUID(response.headers["x-request-id"]).hex == seen[-1]
            assert "X-Request-ID" in response.headers["access-control-expose-headers"]
    assert seen[0] != seen[1]


def test_unhandled_failure_has_safe_body_and_id():
    with patch(
        "app.api.chat.get_service_role_client",
        side_effect=RuntimeError("private-canary"),
    ):
        response = TestClient(app, raise_server_exceptions=False).get(
            "/shared/5cae1742-d390-47c0-a075-be792f620787"
        )
    assert response.status_code == 500
    assert "private-canary" not in response.text
    assert response.headers["x-request-id"]


def test_example_embedding_dimension_and_key_precedence():
    config = Settings(
        _env_file=None,
        embedding_dimensions="768",
        gemini_api_key=" first, ,second, first",
        google_api_key="other",
    )
    assert config.embedding_dimensions == 768
    assert config.gemini_keys() == ["first", "second"]
    assert Settings(gemini_api_key=" , ", google_api_key="backup").gemini_keys() == ["backup"]


@pytest.mark.parametrize("override", [
    {"embedding_dimensions": 1536},
    {"embedding_model": "different-space"},
    {"embedding_provider": "unsupported"},
    {"llm_provider": "unsupported"},
])
def test_reject_unsupported_runtime_config(override):
    with pytest.raises(ValidationError):
        Settings(**override)
