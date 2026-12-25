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


def public_turn(question: dict, answer: dict) -> dict:
    return {
        "user_message": {"role": "user", "content": question["content"]},
        "assistant_message": {
            "role": "assistant",
            "content": answer["content"],
            "citations": answer.get("citations", []),
        },
    }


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
    response = client.post(url, json={**body, "confirmed": True})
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
    response = client.post(url, json={**scope, "confirmed": True})
    create.assert_not_called()
    assert response.status_code == 400


@pytest.mark.parametrize("answer", [original, revision])
def test_single_turn_only_shares_selected_version(database, answer):
    messages, create = database
    response = client.post(
        url,
        json={"confirmed": True, "shareType": "single_turn", "messageId": answer["id"]},
    )
    assert response.status_code == 201
    messages.assert_called_once_with(
        client=ANY, thread_id=thread_id, include_citations=True
    )
    create.assert_called_once()
    saved = create.call_args.kwargs
    assert saved["target_message_id"] == uuid.UUID(answer["id"])
    assert saved["title"] == prompt["content"]
    assert saved["snapshot_payload"]["turns"] == [public_turn(prompt, answer)]


@pytest.mark.parametrize("answer", [original, revision])
def test_full_thread_shares_one_selected_answer_per_prompt(database, answer):
    _, create = database
    response = client.post(
        url,
        json={"confirmed": True, **full, "message_ids": [answer["id"], private["id"]]},
    )
    assert response.status_code == 201
    create.assert_called_once()
    assert create.call_args.kwargs["snapshot_payload"]["turns"] == [
        public_turn(prompt, answer),
        public_turn(other, private),
    ]


@pytest.mark.parametrize(
    "thread", [None, {"user_id": str(uuid.uuid4())}]
)
def test_unavailable_thread_never_reads_messages_or_writes(database, thread):
    messages, create = database
    with patch("app.api.chat.chats.get_thread", return_value=thread):
        response = client.post(url, json={**single(original), "confirmed": True})
    assert response.status_code == 404
    messages.assert_not_called()
    create.assert_not_called()


@pytest.mark.parametrize(
    "confirmation", [{}, {"confirmed": False}, {"confirmed": 1}, {"confirmed": "true"}]
)
def test_no_snapshot_without_confirmation(database, confirmation):
    _, create = database
    body = {"share_type": "single_turn", "message_id": original["id"], **confirmation}
    response = client.post(url, json=body)
    create.assert_not_called()
    assert response.status_code == 422


def test_minimize_new_and_legacy_snapshots(database):
    messages, create = database
    question = {**prompt, "ai_sdk_metadata": {"content": "old draft"}}
    answer = {
        **original,
        "thread_id": str(thread_id),
        "citations": [
            {
                "citation_index": 1,
                "snippet": "public quote",
                "chunk_id": "private",
                "extra": "private",
            }
        ],
    }
    messages.return_value = [question, answer]
    expected = {
        "turns": [
            {
                "user_message": {"role": "user", "content": prompt["content"]},
                "assistant_message": {
                    "role": "assistant",
                    "content": original["content"],
                    "citations": [{"citation_index": 1, "snippet": "public quote"}],
                },
            }
        ]
    }
    share_id = uuid.uuid4()
    legacy = {
        "target_message_id": original["id"],
        "id": str(share_id),
        "thread_id": str(thread_id),
        "title": "private",
        "created_at": "2026-01-01T00:00:00Z",
        "share_type": "single_turn",
        "snapshot_payload": {
            "title": "private",
            "turns": [{"user_message": question, "assistant_message": answer}],
        },
    }
    with patch("app.api.chat.chats.get_snapshot", return_value=legacy):
        response = client.get(f"/shared/{share_id}")
    assert response.json() == {
        "share_type": "single_turn",
        "snapshot_payload": expected,
    }
    assert response.headers["cache-control"] == "no-store"
    assert (
        client.post(url, json={**single(original), "confirmed": True}).status_code
        == 201
    )
    assert create.call_args.kwargs["snapshot_payload"] == expected


def test_revoke_filters_by_owner_and_thread(database):
    with patch("app.api.chat.get_service_role_client") as service:
        response = client.delete(f"/threads/{thread_id}/shares")
    assert response.status_code == 204
    service.return_value.table.assert_called_once_with("shared_snapshots")
    delete = service.return_value.table.return_value.delete.return_value
    delete.eq.assert_called_once_with("user_id", str(owner.id))
    delete.eq.return_value.eq.assert_called_once_with("thread_id", str(thread_id))
    delete.eq.return_value.eq.return_value.execute.assert_called_once()


def test_anonymous_revoke():
    assert client.delete(f"/threads/{thread_id}/shares").status_code == 401


@pytest.mark.parametrize(
    "scope,turns",
    [
        ("unknown", [(prompt, original)]),
        ("single_turn", [(prompt, original)]),
        ("single_turn", [(other, revision)]),
        ("full_thread", [(prompt, original), (prompt, revision)]),
        ("full_thread", [(prompt, other)]),
    ],
)
def test_ambiguous_legacy_link_is_unavailable(scope, turns):
    snapshot = {
        "share_type": scope,
        "target_message_id": revision["id"],
        "snapshot_payload": {
            "turns": [
                {"user_message": question, "assistant_message": answer}
                for question, answer in turns
            ]
        },
    }
    with patch("app.api.chat.chats.get_snapshot", return_value=snapshot):
        response = client.get(f"/shared/{uuid.uuid4()}")
    assert response.status_code == 404


@pytest.mark.parametrize("scope", [single(original), full])
@pytest.mark.parametrize("reason", ["legacy", None, "figure", "Rejected text"])
def test_withhold_flagged_draft_in_new_and_saved_shares(database, scope, reason):
    messages, create = database
    answer = {
        **original,
        "content": (
            "Rejected draft\n\n> [!WARNING]\n"
            "> **Grounding Verification Alert**: Some citations in this response could not be "
            "verified against the ingested corpus. Unverified claims have been flagged."
        ),
        "citations": [{"citation_index": 1, "snippet": "Rejected excerpt"}],
    }
    if reason != "legacy":
        answer["content"] = "Rejected draft"
        answer["ai_sdk_metadata"] = {"grounding_failed": True, "grounding_reason": reason}
    messages.return_value = [prompt, answer]
    assert client.post(url, json={**scope, "confirmed": True}).status_code == 201
    saved = create.call_args.kwargs["snapshot_payload"]
    public = saved["turns"][0]["assistant_message"]
    assert "could not verify" in public["content"]
    assert ("reported figure" in public["content"]) == (reason == "figure")
    assert "ai_sdk_metadata" not in public
    assert "Rejected" not in str(saved)
    assert public["citations"] == []
    raw = {"turns": [{"user_message": prompt, "assistant_message": answer}]}
    for payload in (raw, saved):
        snapshot = {
            "share_type": scope["share_type"],
            "target_message_id": original["id"],
            "snapshot_payload": payload,
        }
        with patch("app.api.chat.chats.get_snapshot", return_value=snapshot):
            assert client.get(f"/shared/{uuid.uuid4()}").json()["snapshot_payload"] == saved


def test_historical_excerpt_warning_preserves_public_source_only():
    answer = {
        **original,
        "content": "Microsoft reported FY2024 revenue of $245,122 million [^1].",
        "citations": [{
            "citation_index": 1,
            "excerpt": "Revenue increased $33.2 billion.",
            "source_url": "https://www.sec.gov/Archives/edgar/data/1/2/report.htm",
            "full_context_text": "Private neighboring passage",
            "page": 7,
        }],
    }
    snapshot = {
        "share_type": "full_thread",
        "snapshot_payload": {"turns": [{"user_message": prompt, "assistant_message": answer}]},
    }
    with patch("app.api.chat.chats.get_snapshot", return_value=snapshot):
        payload = client.get(f"/shared/{uuid.uuid4()}").json()["snapshot_payload"]
    assert payload["turns"][0]["assistant_message"]["citations"] == [{
        "citation_index": 1,
        "excerpt": "Revenue increased $33.2 billion.",
        "source_url": "https://www.sec.gov/Archives/edgar/data/1/2/report.htm",
        "page": 7,
        "incomplete_excerpt": True,
    }]
