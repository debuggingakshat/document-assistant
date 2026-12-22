"""Commit an entire generated answer against the thread revision it used."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4, uuid5

from sqlalchemy import delete, func, insert, select, update

from app.database.engine import get_default_engine
from app.database.models import ChatMessage, ChatThread, MessageCitation


class TurnConflict(Exception):
    """The thread changed or the submission was already committed."""


@dataclass(frozen=True)
class TurnWrite:
    owner: UUID
    revision: datetime
    request_id: UUID = field(default_factory=uuid4)
    edit: bool = False
    downstream: tuple[UUID, ...] = ()
    history_size: int | None = None


def save_turn(
    *,
    write: TurnWrite,
    thread_id: UUID,
    parent: UUID | None,
    prompt: str,
    content: str,
    ai_sdk_metadata: dict[str, Any],
    citations: list[dict[str, Any]],
    title: str | None = None,
) -> tuple[UUID, UUID, list[dict[str, Any]]]:
    user_id = parent or uuid4()
    answer_id = uuid5(thread_id, str(write.request_id))
    messages = ChatMessage.__table__
    threads = ChatThread.__table__
    in_thread = messages.c.thread_id == thread_id

    with get_default_engine().begin() as conn:
        # PostgreSQL rechecks the predicate after waiting for a concurrent writer.
        claim = (
            update(threads)
            .where(
                threads.c.id == thread_id,
                threads.c.user_id == write.owner,
                threads.c.updated_at == write.revision,
            )
            .values(updated_at=func.clock_timestamp())
        )
        if title:
            claim = claim.values(title=title)
        if conn.execute(claim).rowcount != 1:
            raise TurnConflict
        if conn.scalar(select(messages.c.id).where(messages.c.id == answer_id)):
            raise TurnConflict

        if parent is None:
            conn.execute(
                insert(messages).values(
                    id=user_id,
                    thread_id=thread_id,
                    role="user",
                    content=prompt,
                    created_at=func.clock_timestamp(),
                )
            )
        else:
            target = in_thread & (messages.c.id == parent) & (messages.c.role == "user")
            if write.edit:
                count = conn.scalar(
                    select(func.count()).select_from(messages).where(in_thread)
                )
                if count != write.history_size:
                    raise TurnConflict
                if write.downstream:
                    removed = conn.execute(
                        delete(messages).where(
                            in_thread, messages.c.id.in_(write.downstream)
                        )
                    )
                    if removed.rowcount != len(write.downstream):
                        raise TurnConflict
                changed = conn.execute(
                    update(messages)
                    .where(target)
                    .values(content=prompt, ai_sdk_metadata=None)
                )
                if changed.rowcount != 1:
                    raise TurnConflict
            elif conn.scalar(select(messages.c.content).where(target)) != prompt:
                raise TurnConflict

        conn.execute(
            insert(messages).values(
                id=answer_id,
                thread_id=thread_id,
                role="assistant",
                content=content,
                ai_sdk_metadata={
                    **ai_sdk_metadata,
                    "parent_user_message_id": str(user_id),
                },
                created_at=func.clock_timestamp(),
            )
        )
        saved = []
        if citations:
            table = MessageCitation.__table__
            rows = [
                {
                    "message_id": answer_id,
                    "chunk_id": c["chunk_id"],
                    "citation_index": c["citation_index"],
                    "ticker": c.get("ticker"),
                    "filing_type": c.get("filing_type"),
                    "filing_date": c.get("filing_date"),
                    "section": c.get("section"),
                    "page": c.get("page"),
                    "excerpt": c["snippet"],
                }
                for c in citations
            ]
            saved = [
                dict(row)
                for row in conn.execute(insert(table).returning(table), rows).mappings()
            ]
    return user_id, answer_id, saved
