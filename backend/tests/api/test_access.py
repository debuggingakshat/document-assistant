"""Access contract for the application routes."""

import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.main import app

client = TestClient(app)


def test_private_routes_reject_anonymous_requests():
    public = {"/", "/health", "/healthz", "/ready", "/shared/{share_id}"}
    routes = app.openapi()["paths"]
    assert public <= routes.keys()
    with patch("app.api.chat.get_service_role_client") as database:
        for path, operations in routes.items():
            if path in public:
                continue
            url = path.format(thread_id=uuid.uuid4(), message_id=uuid.uuid4())
            for method in operations:
                assert client.request(method, url).status_code == 401, (method, path)
        database.assert_not_called()


def test_private_history_cannot_be_cached(monkeypatch):
    user = AuthenticatedUser(id=uuid.uuid4(), email="reader@example.org")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)
    with patch("app.api.chat.chats.list_threads", return_value=[]) as lookup:
        response = client.get("/threads", headers={"Authorization": "Bearer fixture"})
    assert response.status_code == 200
    assert lookup.call_args.kwargs["user_id"] == user.id
    assert response.headers.get("cache-control") == "no-store"
