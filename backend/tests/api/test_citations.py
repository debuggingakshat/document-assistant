"""Exercise the citation route through the real query builder with synthetic rows."""

import uuid
from unittest.mock import patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.database.supabase import get_service_role_client
from app.main import app

OWNER = uuid.uuid4()
MESSAGE = uuid.uuid4()
CITATIONS = [{"citation_index": 1}, {"citation_index": 2}]
client = TestClient(app)


def test_anonymous_citations() -> None:
    with patch("app.api.chat.get_service_role_client") as database:
        assert client.get(f"/messages/{MESSAGE}/citations").status_code == 401
        database.assert_not_called()


@pytest.mark.parametrize(
    ("user_id", "message_id", "rows", "status"),
    [
        pytest.param(OWNER, MESSAGE, CITATIONS, 200, id="owner"),
        pytest.param(OWNER, MESSAGE, [], 200, id="no-citations"),
        pytest.param(uuid.uuid4(), MESSAGE, CITATIONS, 404, id="other-user"),
        pytest.param(OWNER, uuid.uuid4(), CITATIONS, 404, id="missing"),
    ],
)
def test_citation_access(
    monkeypatch: pytest.MonkeyPatch,
    user_id: uuid.UUID,
    message_id: uuid.UUID,
    rows: list[dict[str, int]],
    status: int,
) -> None:
    user = AuthenticatedUser(id=user_id, email="reader@example.com")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: user)

    def respond(request: httpx.Request, **kwargs: object) -> httpx.Response:
        query = request.url.params
        assert request.url.path.endswith("/chat_messages")
        assert "chat_threads!inner(" in query["select"]
        assert "message_citations(*)" in query["select"]
        assert query["id"] == f"eq.{message_id}"
        assert query["chat_threads.user_id"] == f"eq.{user_id}"
        result = []
        if user_id == OWNER and message_id == MESSAGE:
            result = [{"message_citations": list(reversed(rows))}]
        return httpx.Response(200, json=result, request=request)

    with patch.object(get_service_role_client().postgrest.session, "send", respond):
        response = client.get(f"/messages/{message_id}/citations")
    assert response.status_code == status
    assert response.json() == (
        rows if status == 200 else {"detail": "Message not found"}
    )
