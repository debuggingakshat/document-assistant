from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from app.api import chat
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.main import app


@pytest.fixture
def turn(monkeypatch):
    owner = AuthenticatedUser(id=uuid4(), email="owner@example.org")
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: owner)
    db = Mock()
    monkeypatch.setattr(chat, "get_service_role_client", lambda: db)
    monkeypatch.setattr(
        chat.chats,
        "get_thread",
        lambda *a, **kw: {
            "user_id": str(owner.id),
            "updated_at": "2026-01-01T00:00:00Z",
        },
    )
    thread = str(uuid4())
    rows = [
        {"id": str(uuid4()), "role": role, "content": text, "thread_id": thread}
        for role, text in [
            ("user", "First"),
            ("assistant", "A"),
            ("user", "Second"),
            ("assistant", "B"),
            ("assistant", "A2"),
        ]
    ]
    rows[-1]["ai_sdk_metadata"] = {"parent_user_message_id": rows[0]["id"]}
    monkeypatch.setattr(chat.chats, "list_messages", lambda *a, **kw: rows)
    title = Mock()
    monkeypatch.setattr(chat.chats, "update_thread", title)

    async def stream(**kwargs):
        yield '2:[{"type":"user_message","messageId":"u"}]\n'
        yield '2:[{"type":"model_resolved","messageId":"a","actualModel":"test","requestedModel":"test","wasSwitched":false,"groundingFailed":false}]\n'
        yield '0:"ok"\n'
        yield 'd:{"finishReason":"stop"}\n'

    call = Mock(side_effect=stream)
    monkeypatch.setattr(chat, "stream_orchestrated_turn", call)

    def send(content="First", **options):
        if "editMessageId" in options:
            options.setdefault("confirmEdit", True)
            options.setdefault("lastMessageId", rows[-1]["id"])
        return TestClient(app).post(
            "/chat/stream",
            json={
                "threadId": thread,
                "messages": [{"role": "user", "content": content}],
                **options,
            },
        )

    return rows, send, db, call, title


@pytest.mark.parametrize("field", ["editMessageId", "parentUserMessageId"])
@pytest.mark.parametrize("target", ["", "user-123", "assistant", "foreign"])
def test_reject_invalid_targets_before_writes(turn, field, target):
    rows, send, db, call, title = turn
    value = {"assistant": rows[1]["id"], "foreign": str(uuid4())}.get(target, target)
    assert send(**{field: value}).status_code in (400, 404, 422)
    assert not db.mock_calls
    call.assert_not_called()
    title.assert_not_called()


def test_conflicting_edit_and_stale_retry(turn):
    rows, send, db, call, title = turn
    assert (
        send(editMessageId=rows[0]["id"], parentUserMessageId=rows[2]["id"]).status_code
        == 400
    )
    assert send("Different", parentUserMessageId=rows[0]["id"]).status_code == 409
    assert not db.mock_calls
    title.assert_not_called()
    call.assert_not_called()


def test_retry_uses_only_earlier_turns(turn):
    rows, send, db, call, title = turn
    assert send(parentUserMessageId=rows[0]["id"]).status_code == 200
    args = call.call_args.kwargs
    assert args["parent_user_message_id"] == UUID(rows[0]["id"])
    assert args["prior_history"] == []
    assert not args["retitle"]
    assert not db.mock_calls
    title.assert_not_called()


@pytest.mark.parametrize("index", [0, 2])
def test_edit_preserves_earlier_versions(turn, index):
    rows, send, db, call, title = turn
    target = rows[index]["id"]
    assert (
        send("Updated", editMessageId=target, parentUserMessageId=target).status_code
        == 200
    )
    args = call.call_args.kwargs
    assert args["retitle"] == (index == 0)
    title.assert_not_called()
    assert args["prior_history"] == ([rows[0], rows[4]] if index else [])
    assert not db.mock_calls
    removed = list(map(str, args["write"].downstream))
    assert removed == ([rows[3]["id"]] if index else [r["id"] for r in rows[1:]])


def test_unknown_stored_parent_prevents_truncation(turn):
    rows, send, db, call, title = turn
    rows[-1]["ai_sdk_metadata"]["parent_user_message_id"] = str(uuid4())
    assert send("Changed", editMessageId=rows[2]["id"]).status_code == 409
    assert not db.mock_calls
    title.assert_not_called()
    call.assert_not_called()


@pytest.mark.parametrize(
    "extra", [{"confirmEdit": False}, {"lastMessageId": str(uuid4())}]
)
def test_unconfirmed_or_outdated_edit_is_rejected(turn, extra):
    rows, send, db, call, title = turn
    assert send("Changed", editMessageId=rows[0]["id"], **extra).status_code in (
        400,
        409,
    )
    assert not db.mock_calls
    title.assert_not_called()
    call.assert_not_called()
