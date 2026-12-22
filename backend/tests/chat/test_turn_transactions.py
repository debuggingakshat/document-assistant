"""Opt-in checks against a disposable PostgreSQL socket, never the app URL."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, insert, select
from sqlalchemy.engine import URL
from sqlalchemy.schema import CreateSchema, DropSchema

from app.database import turns
from app.database.models import ChatMessage, ChatThread, MessageCitation, Profile

pytestmark = pytest.mark.integration


@pytest.fixture
def db(monkeypatch):
    socket = os.environ.get("TEST_POSTGRES_SOCKET")
    if not socket:
        pytest.skip("Set TEST_POSTGRES_SOCKET to a disposable PostgreSQL Unix socket")
    path = Path(socket).resolve()
    assert path.is_socket() and path.name.startswith(".s.PGSQL.")
    schema = "turn_test_" + uuid4().hex
    engine = create_engine(
        URL.create("postgresql+psycopg", database="postgres", username="localtest"),
        connect_args={
            "host": str(path.parent),
            "port": int(path.suffix[1:]),
            "options": f"-csearch_path={schema}",
        },
    )
    monkeypatch.setattr(turns, "get_default_engine", lambda: engine)
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
        conn.exec_driver_sql("CREATE TABLE document_chunks (id uuid PRIMARY KEY)")
        for model in (Profile, ChatThread, ChatMessage, MessageCitation):
            model.__table__.create(conn)
    try:
        yield engine
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


@pytest.fixture
def original(db):
    owner, thread, chunk = uuid4(), uuid4(), uuid4()
    with db.begin() as conn:
        conn.execute(insert(Profile).values(id=owner, email="example@example.org"))
        revision = conn.scalar(
            insert(ChatThread)
            .values(id=thread, user_id=owner, title="Original")
            .returning(ChatThread.updated_at)
        )
        conn.exec_driver_sql("INSERT INTO document_chunks VALUES (%s)", (chunk,))
    return {
        "write": turns.TurnWrite(owner, revision),
        "thread_id": thread,
        "parent": None,
        "prompt": "Original question",
        "content": "Original answer",
        "ai_sdk_metadata": {},
        "citations": [{"chunk_id": chunk, "citation_index": 1, "snippet": "Evidence"}],
    }


def snapshot(db):
    with db.connect() as conn:
        return [
            conn.execute(select(m).order_by(m.id)).all()
            for m in (ChatThread, ChatMessage, MessageCitation)
        ]


@pytest.mark.parametrize(
    "failure", ["chat_threads", "delete", "prompt", "answer", "citation", "new_prompt"]
)
def test_every_write_rolls_back(db, original, failure):
    user, answer, _ = turns.save_turn(**original)
    before = snapshot(db)
    edit = failure != "new_prompt"
    write = turns.TurnWrite(
        original["write"].owner,
        before[0][0].updated_at,
        edit=edit,
        history_size=2,
        downstream=(answer,) if edit else (),
    )
    args = dict(
        original,
        write=write,
        title="Changed",
        prompt="Updated",
        parent=user if edit else None,
    )
    stop = {
        "chat_threads": "UPDATE chat_threads",
        "delete": "DELETE FROM chat_messages",
        "prompt": "UPDATE chat_messages",
        "answer": "INSERT INTO chat_messages",
        "citation": "INSERT INTO message_citations",
        "new_prompt": "INSERT INTO chat_messages",
    }[failure]

    def interrupt(conn, cursor, statement, *args):
        if statement.startswith(stop):
            raise RuntimeError("interrupted after write")

    event.listen(db, "after_cursor_execute", interrupt)
    try:
        with pytest.raises(RuntimeError, match="interrupted after write"):
            turns.save_turn(**args)
    finally:
        event.remove(db, "after_cursor_execute", interrupt)
    assert snapshot(db) == before
    new_user, new_answer, saved = turns.save_turn(**args)
    after = snapshot(db)
    assert len(after[1]) == (2 if edit else 4)
    assert (new_user == user) == edit
    assert saved[0]["message_id"] == new_answer
    assert len(after[2]) == (1 if edit else 2)
    assert after[0][0].title == "Changed"
    assert next(m for m in after[1] if m.id == new_answer).ai_sdk_metadata[
        "parent_user_message_id"
    ] == str(new_user)


@pytest.mark.parametrize("same_request", [True, False])
def test_competing_submissions_and_replay(db, original, same_request):
    barrier = Barrier(2)

    def send(write):
        barrier.wait(timeout=5)
        try:
            turns.save_turn(**dict(original, write=write))
        except turns.TurnConflict:
            return None
        return write

    first = original["write"]
    second = first if same_request else replace(first, request_id=uuid4())
    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [w for w in pool.map(send, [first, second]) if w]
    assert len(winners) == 1
    before = snapshot(db)
    assert len(before[1]) == 2 and len(before[2]) == 1
    replay = replace(winners[0], revision=before[0][0].updated_at)
    with pytest.raises(turns.TurnConflict):
        turns.save_turn(**dict(original, write=replay))
    assert snapshot(db) == before


def test_edit_racing_an_append_cannot_erase_the_new_turn(db, original):
    user, answer, _ = turns.save_turn(**original)
    revision = snapshot(db)[0][0].updated_at
    append = turns.TurnWrite(original["write"].owner, revision)
    edit = replace(
        append, request_id=uuid4(), edit=True, history_size=2, downstream=(answer,)
    )
    barrier = Barrier(2)

    def submit(write):
        barrier.wait(timeout=5)
        try:
            turns.save_turn(
                **dict(
                    original,
                    write=write,
                    parent=user if write.edit else None,
                    prompt="Edited" if write.edit else "Next",
                )
            )
        except turns.TurnConflict:
            return None
        return write

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = [w for w in pool.map(submit, [append, edit]) if w]
    assert len(winners) == 1
    _, messages, citations = snapshot(db)
    prompts = {m.content for m in messages if m.role == "user"}
    assert prompts == ({"Edited"} if winners[0].edit else {"Original question", "Next"})
    assert len(messages) == 2 * len(citations) == 2 * len(prompts)


def test_wrong_owner_and_incomplete_history_cannot_replace_messages(db, original):
    user, answer, _ = turns.save_turn(**original)
    before = snapshot(db)
    write = turns.TurnWrite(
        original["write"].owner,
        before[0][0].updated_at,
        edit=True,
        history_size=2,
        downstream=(answer,),
    )
    for invalid in (replace(write, owner=uuid4()), replace(write, history_size=1)):
        with pytest.raises(turns.TurnConflict):
            turns.save_turn(**dict(original, write=invalid, parent=user))
    assert snapshot(db) == before
