"""Check the exact public snapshot at the database write boundary."""

import uuid
from unittest.mock import ANY, patch

import pytest
from fastapi.testclient import TestClient

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.main import app

owner = AuthenticatedUser(id=uuid.uuid4(), email="owner@example.com")
thread_id = uuid.uuid4()
url = f"/threads/{thread_id}/share"
client = TestClient(app)


def message(role: str, content: str) -> dict:
    return {"id": str(uuid.uuid4()), "role": role, "content": content}


prompt = message("user", "First question")
original = message("assistant", "First answer")
other = message("user", "Private question")
private = message("assistant", "Private answer")
revision = {
    **message("assistant", "Revised answer"),
    "ai_sdk_metadata": {"parent_user_message_id": prompt["id"]},
    "citations": [{"citation_index": 1}],
}
history = [prompt, original, other, private, revision]
full = {"share_type": "full_thread"}


def single(target: dict) -> dict:
    return {"share_type": "single_turn", "message_id": target["id"]}


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: owner)
    with (
        patch("app.api.chat.get_service_role_client"),
        patch(
            "app.api.chat.chats.get_thread",
            return_value={"user_id": str(owner.id), "title": "Private title"},
        ),
        patch("app.api.chat.chats.list_messages", return_value=history) as messages,
        patch(
            "app.api.chat.chats.create_snapshot", return_value={"id": str(uuid.uuid4())}
        ) as create,
    ):
        yield messages, create


@pytest.mark.parametrize(
    "body,rows,status",
    [
        ({}, history, 422),
        ({"share_type": "unknown"}, history, 422),
        ({"share_type": "single_turn"}, history, 422),
        ({"shareType": "single_turn", "messageId": "bad"}, history, 422),
        ({**full, "message_id": original["id"]}, history, 422),
        ({**full, "shareType": "single_turn"}, history, 422),
        (single(message("assistant", "Different thread")), history, 404),
        (single(other), history, 404),
        (single(original), [original], 400),
        (full, [], 400),
        (full, [prompt], 400),
        (full, [original], 400),
        (full, history, 400),
        (full, [prompt, original, other], 400),
        ({**single(original), "message_ids": [private["id"]]}, history, 422),
        ({**full, "message_ids": [private["id"], original["id"]]}, history, 400),
        (
            {**full, "message_ids": [original["id"], private["id"], str(uuid.uuid4())]},
            history,
            400,
        ),
        ({**full, "message_ids": []}, history, 422),
        ({**full, "message_ids": [original["id"]]}, history, 400),
        ({**full, "message_ids": [original["id"], revision["id"]]}, history, 400),
        ({**full, "message_ids": [original["id"], original["id"]]}, history, 400),
        ({**full, "message_ids": [original["id"], other["id"]]}, history, 400),
    ],
)
def test_rejected_shares_never_write(database, body, rows, status):
    messages, create = database
    messages.return_value = rows
    response = client.post(url, json=body)
    create.assert_not_called()
    assert response.status_code == status


@pytest.mark.parametrize("parent", [None, "", original["id"], str(uuid.uuid4())])
@pytest.mark.parametrize("scope", [single(revision), full])
def test_invalid_parent_never_uses_nearest_prompt(database, parent, scope):
    messages, create = database
    messages.return_value = [
        other,
        {**revision, "ai_sdk_metadata": {"parent_user_message_id": parent}},
    ]
    response = client.post(url, json=scope)
    create.assert_not_called()
    assert response.status_code == 400


@pytest.mark.parametrize("answer", [original, revision])
def test_single_turn_only_shares_selected_version(database, answer):
    messages, create = database
    response = client.post(
        url, json={"shareType": "single_turn", "messageId": answer["id"]}
    )
    assert response.status_code == 201
    messages.assert_called_once_with(
        client=ANY, thread_id=thread_id, include_citations=True
    )
    create.assert_called_once()
    saved = create.call_args.kwargs
    assert saved["target_message_id"] == uuid.UUID(answer["id"])
    assert saved["title"] == prompt["content"]
    assert saved["snapshot_payload"]["turns"] == [
        {"user_message": prompt, "assistant_message": answer}
    ]


@pytest.mark.parametrize("answer", [original, revision])
def test_full_thread_shares_one_selected_answer_per_prompt(database, answer):
    _, create = database
    response = client.post(
        url, json={**full, "message_ids": [answer["id"], private["id"]]}
    )
    assert response.status_code == 201
    create.assert_called_once()
    assert create.call_args.kwargs["snapshot_payload"]["turns"] == [
        {"user_message": prompt, "assistant_message": answer},
        {"user_message": other, "assistant_message": private},
    ]


@pytest.mark.parametrize(
    "thread,status", [(None, 404), ({"user_id": str(uuid.uuid4())}, 403)]
)
def test_unavailable_thread_never_reads_messages_or_writes(database, thread, status):
    messages, create = database
    with patch("app.api.chat.chats.get_thread", return_value=thread):
        response = client.post(url, json=single(original))
    assert response.status_code == status
    messages.assert_not_called()
    create.assert_not_called()
