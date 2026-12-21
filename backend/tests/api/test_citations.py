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
        assert "message_citations(*," in query["select"]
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


def test_flagged_history_and_citations() -> None:
    from app.database.chats import list_citations, list_messages

    thread = uuid.uuid4()
    content = (
        "Rejected draft\n\n> [!WARNING]\n"
        "> **Grounding Verification Alert**: Some citations in this response could not be "
        "verified against the ingested corpus. Unverified claims have been flagged."
    )
    parent = str(uuid.uuid4())

    def respond(request: httpx.Request, **kwargs: object) -> httpx.Response:
        answer = {
            "role": "assistant",
            "content": content,
            "ai_sdk_metadata": {
                "parent_user_message_id": parent,
                "suggested_followups": ["Rejected hint"],
            },
        }
        query = request.url.params
        if "message_citations" in query["select"]:
            answer["message_citations"] = CITATIONS
        if "id" in query:
            assert "content" in query["select"]
            rows = [answer]
        else:
            rows = [{"role": "user", "content": content}, answer]
        return httpx.Response(200, json=rows, request=request)

    db = get_service_role_client()
    with patch.object(db.postgrest.session, "send", respond):
        for include in (True, False):
            prompt, answer = list_messages(db, thread, include_citations=include)
            assert prompt["content"] == content
            assert "Rejected" not in str(answer)
            assert "could not verify" in answer["content"]
            assert answer["ai_sdk_metadata"]["parent_user_message_id"] == parent
            assert answer["ai_sdk_metadata"]["grounding_failed"]
            assert not answer.get("citations")
        assert list_citations(db, MESSAGE, OWNER) == []


def test_historical_filing_details() -> None:
    from app.database.chats import list_citations, list_messages

    document = {
        "fiscal_year": 2024,
        "filing_date": "2025-02-07",
        "ticker": "AMZN",
        "company_name": "Amazon",
        "filing_type": "10-K",
        "source_url": "https://www.sec.gov/Archives/edgar/data/1/2/report.htm",
    }
    chunk = {
        "source_documents": document,
        "chunk_text": "Full passage",
        "metadata": {"headings": ["Item 7"], "page": 8, "is_table": True},
    }

    def respond(request: httpx.Request, **kwargs: object) -> httpx.Response:
        assert "source_documents(" in request.url.params["select"]
        row = {"citation_index": 7, "excerpt": "passage", "document_chunks": chunk}
        return httpx.Response(
            200,
            json=[
                {"role": "assistant", "content": "See [^7]", "message_citations": [row]}
            ],
            request=request,
        )

    db = get_service_role_client()
    with patch.object(db.postgrest.session, "send", respond):
        rows = list_messages(db, MESSAGE)[0]["citations"]
        assert list_citations(db, MESSAGE, OWNER) == rows
    assert rows == [
        {
            **document,
            "citation_index": 7,
            "excerpt": "passage",
            "snippet": "passage",
            "full_context_text": "Full passage",
            "section": "Item 7",
            "page": 8,
            "is_table": True,
        }
    ]
