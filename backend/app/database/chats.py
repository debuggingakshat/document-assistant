"""Database access functions for chat threads and messages."""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from supabase import Client

from app.grounding.evidence import scaled_quote, unsupported_markers
from app.grounding.validator import WITHHELD_ANSWER

# Earlier releases appended this exact footer to a rejected assistant draft.
_LEGACY_WARNING = (
    "\n\n> [!WARNING]\n"
    "> **Grounding Verification Alert**: Some citations in this response could not be "
    "verified against the ingested corpus. Unverified claims have been flagged."
)


def visible_message(message: dict[str, Any]) -> dict[str, Any]:
    metadata = message.get("ai_sdk_metadata") or {}
    if message.get("role") != "assistant" or not (
        metadata.get("grounding_failed")
        or message["content"].rstrip().endswith(_LEGACY_WARNING)
    ):
        if message.get("role") == "assistant" and message.get("citations"):
            snippets = {
                f"[^{c.get('citation_index')}]": scaled_quote(c.get("section"), c.get("snippet") or c.get("excerpt") or "")
                for c in message["citations"]
            }
            missing = unsupported_markers(message["content"], snippets)
            for citation in message["citations"]:
                if f"[^{citation.get('citation_index')}]" in missing:
                    citation["incomplete_excerpt"] = True
        return message

    safe_keys = ("parent_user_message_id", "model", "requested_model", "was_switched")
    return {
        **message,
        "content": WITHHELD_ANSWER,
        "citations": [],
        "ai_sdk_metadata": {
            **{key: metadata[key] for key in safe_keys if key in metadata},
            "grounding_failed": True,
        },
    }


def ensure_profile(client: Client, user_id: uuid.UUID, email: str) -> None:
    """Ensure a row exists in profiles for foreign key constraints."""
    client.table("profiles").upsert(
        {
            "id": str(user_id),
            "email": email,
        },
        on_conflict="id",
    ).execute()


def create_thread(
    client: Client, user_id: uuid.UUID, title: str | None = None
) -> dict[str, Any]:
    """Create a new chat thread for the given user."""
    payload: dict[str, Any] = {"user_id": str(user_id)}
    if title is not None:
        payload["title"] = title

    response = client.table("chat_threads").insert(payload).execute()
    data = response.data
    if not data or len(data) == 0:
        msg = "Failed to create chat thread"
        raise RuntimeError(msg)
    return data[0]


def _pages(query: Callable[[], Any]) -> list[dict[str, Any]]:
    """Advance by the returned count even when PostgREST caps a page early."""
    rows = []
    total = None
    while True:
        page = query().range(len(rows), len(rows) + 499).execute()
        batch = page.data or []
        if total is None:
            total = page.count
        elif page.count != total or not batch:
            raise RuntimeError("History changed while loading pages")
        rows.extend(batch)
        if total is None or len(rows) >= total:
            return rows


def list_threads(
    client: Client,
    user_id: uuid.UUID,
    include_archived: bool = False,
    only_archived: bool = False,
) -> list[dict[str, Any]]:
    """List chat threads belonging to the user.

    By default, excludes archived threads and sorts pinned threads first,
    then by updated_at descending.
    """

    def query():
        selected = (
            client.table("chat_threads")
            .select("*", count="exact")
            .eq("user_id", str(user_id))
        )
        if only_archived or not include_archived:
            selected = selected.eq("is_archived", only_archived)
        return (
            selected.order("is_pinned", desc=True)
            .order("updated_at", desc=True)
            .order("id")
        )

    return _pages(query)


def get_thread(client: Client, thread_id: uuid.UUID) -> dict[str, Any] | None:
    """Fetch a single thread by id, or None if not found."""
    response = (
        client.table("chat_threads")
        .select("*")
        .eq("id", str(thread_id))
        .maybe_single()
        .execute()
    )
    return response.data if response else None


def update_thread(
    client: Client,
    thread_id: uuid.UUID,
    title: str | None = None,
    is_pinned: bool | None = None,
    is_archived: bool | None = None,
) -> dict[str, Any]:
    """Update a thread's title, pin status, or archive status."""
    payload: dict[str, Any] = {"updated_at": datetime.now(UTC).isoformat()}
    if title is not None:
        payload["title"] = title
    if is_pinned is not None:
        payload["is_pinned"] = is_pinned
    if is_archived is not None:
        payload["is_archived"] = is_archived

    response = (
        client.table("chat_threads")
        .update(payload)
        .eq("id", str(thread_id))
        .execute()
    )
    data = response.data
    if not data or len(data) == 0:
        msg = "Failed to update thread"
        raise RuntimeError(msg)
    return data[0]


def delete_thread(client: Client, thread_id: uuid.UUID) -> None:
    """Delete a thread by id. Cascades to its messages and citations."""
    client.table("chat_threads").delete().eq("id", str(thread_id)).execute()


_CITATIONS = (
    "message_citations(*,document_chunks(chunk_text,metadata,"
    "source_documents(company_name,ticker,fiscal_year,filing_date,filing_type,source_url)))"
)


def _citation_details(row: dict[str, Any]) -> dict[str, Any]:
    chunk = row.pop("document_chunks", None) or {}
    document = chunk.get("source_documents") or {}
    metadata = chunk.get("metadata") or {}
    row.update(document)
    if row.get("excerpt"):
        row["snippet"] = row["excerpt"]
    if chunk.get("chunk_text"):
        row["full_context_text"] = chunk["chunk_text"]
    if metadata.get("headings") and not scaled_quote(row.get("section"), ""):
        row["section"] = " > ".join(metadata["headings"])
    if metadata.get("page") and not row.get("page"):
        row["page"] = metadata["page"]
    if "is_table" in metadata:
        row["is_table"] = metadata["is_table"]
    return row


def list_messages(
    client: Client,
    thread_id: uuid.UUID,
    include_citations: bool = True,
) -> list[dict[str, Any]]:
    """List all messages in a thread in chronological order, with relational embedded citations."""
    select_query = f"*,{_CITATIONS}" if include_citations else "*"
    data = _pages(
        lambda: (
            client.table("chat_messages")
            .select(select_query, count="exact")
            .eq("thread_id", str(thread_id))
            .order("created_at")
            .order("id")
        )
    )
    if include_citations:
        for m in data:
            raw_cits = m.pop("message_citations", []) or []
            raw_cits.sort(key=lambda x: x.get("citation_index", 0))
            m["citations"] = [_citation_details(c) for c in raw_cits]
    return [visible_message(row) for row in data]


def save_message(
    client: Client,
    thread_id: uuid.UUID,
    role: str,
    content: str,
    ai_sdk_metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Insert a message and update thread's updated_at timestamp."""
    payload: dict[str, Any] = {
        "thread_id": str(thread_id),
        "role": role,
        "content": content,
    }
    if ai_sdk_metadata is not None:
        payload["ai_sdk_metadata"] = ai_sdk_metadata

    response = client.table("chat_messages").insert(payload).execute()
    data = response.data
    if not data or len(data) == 0:
        msg = "Failed to save message"
        raise RuntimeError(msg)

    # Touch thread updated_at
    client.table("chat_threads").update(
        {"updated_at": datetime.now(UTC).isoformat()}
    ).eq("id", str(thread_id)).execute()

    return data[0]


def save_citations(
    client: Client,
    message_id: uuid.UUID,
    citations: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Insert normalized citation rows for an assistant message."""
    if not citations:
        return []

    rows: list[dict[str, Any]] = []
    for c in citations:
        rows.append(
            {
                "message_id": str(message_id),
                "chunk_id": str(c["chunk_id"]),
                "citation_index": c["citation_index"],
                "ticker": c.get("ticker"),
                "filing_type": c.get("filing_type"),
                "filing_date": c.get("filing_date"),
                "section": c.get("section"),
                "page": c.get("page"),
                "excerpt": c.get("snippet") or c.get("excerpt"),
            }
        )

    response = client.table("message_citations").insert(rows).execute()
    return response.data if response else None or []


def list_citations(
    client: Client, message_id: uuid.UUID, user_id: uuid.UUID
) -> list[dict[str, Any]] | None:
    """Return None for missing or inaccessible messages, including across accounts."""
    response = (
        client.table("chat_messages")
        .select(f"role,content,ai_sdk_metadata,chat_threads!inner(user_id),{_CITATIONS}")
        .eq("id", str(message_id))
        .eq("chat_threads.user_id", str(user_id))
        .execute()
    )
    if not response.data:
        return None
    row = response.data[0]
    row["citations"] = [_citation_details(c) for c in row.pop("message_citations")]
    return sorted(visible_message(row)["citations"], key=lambda c: c["citation_index"])


def create_snapshot(
    client: Client,
    thread_id: uuid.UUID,
    user_id: uuid.UUID,
    share_type: str,
    title: str,
    snapshot_payload: dict[str, Any],
    target_message_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """Insert an immutable public snapshot for a research thread or turn."""
    payload: dict[str, Any] = {
        "thread_id": str(thread_id),
        "user_id": str(user_id),
        "share_type": share_type,
        "title": title,
        "snapshot_payload": snapshot_payload,
    }
    if target_message_id is not None:
        payload["target_message_id"] = str(target_message_id)

    response = client.table("shared_snapshots").insert(payload).execute()
    data = response.data
    if not data or len(data) == 0:
        msg = "Failed to create shared snapshot"
        raise RuntimeError(msg)
    return data[0]


def get_snapshot(client: Client, share_id: uuid.UUID) -> dict[str, Any] | None:
    """Fetch an immutable shared snapshot by primary key ID."""
    response = (
        client.table("shared_snapshots")
        .select("share_type,target_message_id,snapshot_payload")
        .eq("id", str(share_id))
        .maybe_single()
        .execute()
    )
    return response.data if response else None


def revoke_snapshots(client: Client, user_id: uuid.UUID, thread_id: uuid.UUID) -> None:
    (
        client.table("shared_snapshots")
        .delete()
        .eq("user_id", str(user_id))
        .eq("thread_id", str(thread_id))
        .execute()
    )
