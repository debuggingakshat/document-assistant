from unittest.mock import patch
from uuid import uuid4

import httpx
import pytest

from app.api.chat import FullThreadShare, _share_turns
from app.database.chats import list_messages, list_threads
from app.database.supabase import get_service_role_client


@pytest.mark.parametrize("kind", ["active", "archived", "messages"])
def test_history_survives_server_page_cap(kind):
    db = get_service_role_client()
    owner = uuid4()
    data = [
        {"id": str(uuid4()), "role": "user", "content": "Same"} for _ in range(1003)
    ]
    calls = []

    def respond(request, **kwargs):
        q = request.url.params
        start = int(q.get("offset", 0))
        calls.append(start)
        if kind == "messages":
            assert q["thread_id"] == f"eq.{owner}"
            assert q["order"] == "created_at.asc,id.asc"
        else:
            assert q["user_id"] == f"eq.{owner}"
            assert q["is_archived"].lower() == ("eq.true" if kind == "archived" else "eq.false")
            assert q["order"] == "is_pinned.desc,updated_at.desc,id.asc"
        page = data[start : start + min(137, int(q.get("limit", 1000)))]
        return httpx.Response(
            206,
            request=request,
            json=page,
            headers={"Content-Range": f"{start}-{start + len(page) - 1}/{len(data)}"},
        )

    with patch.object(db.postgrest.session, "send", respond):
        result = (
            list_messages(db, owner, False)
            if kind == "messages"
            else list_threads(db, owner, only_archived=kind == "archived")
        )
    assert result == data
    assert calls == list(range(0, len(data), 137))


def test_long_snapshot_preserves_selected_version_and_repeated_prompts():
    rows = []
    selected = []
    for _ in range(501):
        prompt, answer = str(uuid4()), str(uuid4())
        rows.extend(
            [
                {"role": "user", "id": prompt, "content": "Same"},
                {"role": "assistant", "id": answer},
            ]
        )
        selected.append(answer)
    selected[0] = str(uuid4())
    rows.append(
        {
            "role": "assistant",
            "id": selected[0],
            "ai_sdk_metadata": {"parent_user_message_id": rows[0]["id"]},
        }
    )
    body = FullThreadShare(
        confirmed=True, share_type="full_thread", message_ids=selected
    )
    turns = _share_turns(rows, body)
    assert [t["assistant_message"]["id"] for t in turns] == selected
    assert turns[0]["user_message"] == rows[0]


def test_repeated_questions_keep_latest_answer_in_original_turn():
    from app.chat.orchestrator import _recent_turns

    rows = [
        {"role": "user", "id": "one", "content": "Again"},
        {"role": "assistant", "content": "Old"},
        {"role": "user", "id": "two", "content": "Again"},
        {"role": "assistant", "content": "Second"},
        {
            "role": "assistant",
            "content": "Revised",
            "ai_sdk_metadata": {"parent_user_message_id": "one"},
        },
    ]
    assert _recent_turns(rows) == [rows[0], rows[4], rows[2], rows[3]]
