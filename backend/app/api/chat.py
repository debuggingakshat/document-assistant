"""Chat API router for thread management and AI streaming."""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.chat.orchestrator import stream_orchestrated_turn
from app.database import chats
from app.database.supabase import get_service_role_client

router = APIRouter(tags=["chat"])


# -----------------------------------------------------------------------------
# Schemas
# -----------------------------------------------------------------------------


class CreateThreadRequest(BaseModel):
    title: str | None = None


class UpdateThreadRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)
    is_pinned: bool | None = None
    is_archived: bool | None = None


class ThreadResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    title: str | None = None
    is_pinned: bool = False
    is_archived: bool = False
    created_at: datetime
    updated_at: datetime


class MessageResponse(BaseModel):
    id: uuid.UUID
    thread_id: uuid.UUID
    role: str
    content: str
    created_at: datetime
    ai_sdk_metadata: dict[str, Any] | None = None
    citations: list[dict[str, Any]] = Field(default_factory=list)


class SingleTurnShare(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share_type: Literal["single_turn"] = Field(
        validation_alias=AliasChoices("shareType", "share_type")
    )
    message_id: uuid.UUID = Field(
        validation_alias=AliasChoices("messageId", "message_id")
    )


class FullThreadShare(BaseModel):
    model_config = ConfigDict(extra="forbid")

    share_type: Literal["full_thread"] = Field(
        validation_alias=AliasChoices("shareType", "share_type")
    )
    message_ids: list[uuid.UUID] | None = Field(
        default=None,
        min_length=1,
        validation_alias=AliasChoices("messageIds", "message_ids"),
    )


class CreateShareResponse(BaseModel):
    share_id: uuid.UUID
    share_url: str
    share_type: str
    title: str


class SharedSnapshotResponse(BaseModel):
    id: uuid.UUID
    thread_id: uuid.UUID
    share_type: str
    title: str
    snapshot_payload: dict[str, Any]
    created_at: datetime


class ChatStreamRequest(BaseModel):
    thread_id: uuid.UUID = Field(
        validation_alias=AliasChoices("threadId", "thread_id"),
    )
    messages: list[dict[str, Any]] = Field(default_factory=list)
    model: str | None = None
    parent_user_message_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("parentUserMessageId", "parent_user_message_id"),
    )
    edit_message_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("editMessageId", "edit_message_id"),
    )

    model_config = ConfigDict(populate_by_name=True)


# -----------------------------------------------------------------------------
# Routes
# -----------------------------------------------------------------------------


@router.get("/threads", response_model=list[ThreadResponse])
async def list_threads(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
    archived: bool = False,
) -> list[dict[str, Any]]:
    """List all chat threads belonging to the authenticated user."""
    client = get_service_role_client()
    return chats.list_threads(
        client=client,
        user_id=user.id,
        only_archived=archived,
        include_archived=False,
    )


@router.post(
    "/threads", response_model=ThreadResponse, status_code=status.HTTP_201_CREATED
)
def create_thread(
    body: CreateThreadRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create a new chat thread for the authenticated user."""
    client = get_service_role_client()
    chats.ensure_profile(client=client, user_id=user.id, email=user.email)
    return chats.create_thread(client=client, user_id=user.id, title=body.title)


@router.patch("/threads/{thread_id}", response_model=ThreadResponse)
async def update_thread(
    thread_id: uuid.UUID,
    body: UpdateThreadRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a chat thread (rename, pin, archive)."""
    client = get_service_role_client()
    thread = chats.get_thread(client=client, thread_id=thread_id)
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found",
        )

    if str(thread.get("user_id")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this thread",
        )

    kwargs: dict[str, Any] = {}
    if body.title is not None:
        kwargs["title"] = body.title.strip()
    if body.is_pinned is not None:
        kwargs["is_pinned"] = body.is_pinned
    if body.is_archived is not None:
        kwargs["is_archived"] = body.is_archived

    return chats.update_thread(
        client=client,
        thread_id=thread_id,
        **kwargs,
    )


@router.delete("/threads/{thread_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_thread(
    thread_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> None:
    """Delete a chat thread and all its messages."""
    client = get_service_role_client()
    thread = chats.get_thread(client=client, thread_id=thread_id)
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found",
        )

    if str(thread.get("user_id")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this thread",
        )

    chats.delete_thread(client=client, thread_id=thread_id)


@router.get("/threads/{thread_id}/messages", response_model=list[MessageResponse])
async def list_thread_messages(
    thread_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Load message history for a specific thread."""
    client = get_service_role_client()
    thread = chats.get_thread(client=client, thread_id=thread_id)
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found",
        )

    if str(thread.get("user_id")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this thread",
        )

    return chats.list_messages(client=client, thread_id=thread_id)


@router.get("/messages/{message_id}/citations")
async def list_message_citations(
    message_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Fetch stored citations for a specific assistant message."""
    client = get_service_role_client()
    citations = await run_in_threadpool(
        chats.list_citations, client=client, message_id=message_id, user_id=user.id
    )
    if citations is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Message not found"
        )
    return citations


@router.post("/chat/stream")
async def chat_stream(
    body: ChatStreamRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> StreamingResponse:
    """Stream an assistant reply in AI SDK-compatible format."""
    client = get_service_role_client()

    # 1. Verify thread existence and ownership
    thread = chats.get_thread(client=client, thread_id=body.thread_id)
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found",
        )

    if str(thread.get("user_id")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this thread",
        )

    # 2. Extract latest user message
    user_message: dict[str, Any] | None = None
    for msg in reversed(body.messages):
        if msg.get("role") == "user":
            user_message = msg
            break

    if user_message is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No user message found in conversation payload",
        )

    raw_content = user_message.get("content")
    content = ""
    if isinstance(raw_content, str):
        content = raw_content.strip()

    if not content:
        parts = user_message.get("parts")
        if isinstance(parts, list):
            text_parts = [
                p.get("text", "")
                for p in parts
                if isinstance(p, dict) and p.get("type") == "text"
            ]
            content = " ".join(text_parts).strip()

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User message content cannot be empty",
        )

    parsed_parent_id: uuid.UUID | None = None
    if body.edit_message_id:
        try:
            target_edit_id = uuid.UUID(body.edit_message_id)
        except (ValueError, TypeError):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid editMessageId UUID format",
            )

        all_msgs = chats.list_messages(client, body.thread_id, include_citations=False)
        target_idx: int | None = None
        for i, m in enumerate(all_msgs):
            if str(m.get("id")) == str(target_edit_id):
                target_idx = i
                break

        if target_idx is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Target message to edit not found in this thread",
            )

        # If editing the very first prompt in thread, reset title so auto-titling regenerates
        if target_idx == 0:
            chats.update_thread(client, body.thread_id, title="Untitled Analysis")
            thread["title"] = "Untitled Analysis"

        # Truncate all downstream messages after target
        downstream_msgs = all_msgs[target_idx + 1 :]
        if downstream_msgs:
            downstream_ids = [str(m["id"]) for m in downstream_msgs]
            client.table("chat_messages").delete().in_("id", downstream_ids).execute()

        # Update the user message's content
        client.table("chat_messages").update({"content": content}).eq("id", str(target_edit_id)).execute()
        parsed_parent_id = target_edit_id
    elif body.parent_user_message_id:
        try:
            parsed_parent_id = uuid.UUID(body.parent_user_message_id)
        except (ValueError, TypeError):
            db_user_msgs = [
                m
                for m in chats.list_messages(client, body.thread_id)
                if m.get("role") == "user"
            ]
            if db_user_msgs:
                parsed_parent_id = uuid.UUID(str(db_user_msgs[-1]["id"]))

    return StreamingResponse(
        stream_orchestrated_turn(
            client=client,
            thread_id=body.thread_id,
            user_content=content,
            user_metadata=user_message,
            model_name=body.model,
            parent_user_message_id=parsed_parent_id,
        ),
        media_type="text/plain; charset=utf-8",
        headers={"x-vercel-ai-data-stream": "v1"},
    )


def _share_turns(
    messages: list[dict[str, Any]], body: SingleTurnShare | FullThreadShare
) -> list[dict[str, Any]]:
    prompts: dict[str, dict[str, Any]] = {}
    answers: dict[str, dict[str, Any]] = {}
    current_prompt = None
    if isinstance(body, SingleTurnShare):
        selected = {str(body.message_id)}
    else:
        selected = {str(mid) for mid in body.message_ids} if body.message_ids else None

    for message in messages:
        if message["role"] == "user":
            current_prompt = str(message["id"])
            prompts[current_prompt] = message
            continue
        if message["role"] != "assistant":
            continue
        if selected is not None and str(message["id"]) not in selected:
            continue

        # Original answers use chronological order. Regenerations can arrive
        # after unrelated prompts and must honor their stored parent.
        metadata = message.get("ai_sdk_metadata") or {}
        parent = metadata.get("parent_user_message_id", current_prompt)
        if not isinstance(parent, str) or parent not in prompts:
            raise HTTPException(400, "Cannot match the answer to its prompt")
        if isinstance(body, SingleTurnShare):
            return [{"user_message": prompts[parent], "assistant_message": message}]
        if parent in answers:
            raise HTTPException(400, "Select one answer per prompt")
        answers[parent] = message

    if isinstance(body, SingleTurnShare):
        raise HTTPException(404, "Assistant message not found")
    if not answers or prompts.keys() != answers.keys():
        raise HTTPException(400, "Select one answer per prompt")
    if body.message_ids is not None:
        actual = [str(answers[key]["id"]) for key in prompts]
        if actual != [str(mid) for mid in body.message_ids]:
            raise HTTPException(400, "Conversation changed. Reload before sharing.")
    return [
        {"user_message": prompt, "assistant_message": answers[key]}
        for key, prompt in prompts.items()
    ]


@router.post(
    "/threads/{thread_id}/share",
    response_model=CreateShareResponse,
    status_code=status.HTTP_201_CREATED,
)
async def share_thread(
    thread_id: uuid.UUID,
    body: SingleTurnShare | FullThreadShare,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Create an immutable public snapshot for a single turn or an entire research thread."""
    client = get_service_role_client()
    thread = await run_in_threadpool(
        chats.get_thread, client=client, thread_id=thread_id
    )
    if thread is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Thread not found",
        )

    if str(thread.get("user_id")) != str(user.id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have permission to share this thread",
        )

    all_messages = await run_in_threadpool(
        chats.list_messages, client=client, thread_id=thread_id, include_citations=True
    )
    turns = _share_turns(all_messages, body)
    target_id = None
    if isinstance(body, SingleTurnShare):
        target_id = body.message_id
        title = (
            turns[0]["user_message"]["content"].strip().split("\n")[0][:100]
            or "SEC Research Analysis"
        )
    else:
        title = thread.get("title") or "SEC Research Analysis"

    payload = {
        "title": title,
        "share_type": body.share_type,
        "created_at": datetime.now(UTC).isoformat(),
        "turns": turns,
    }

    snapshot = await run_in_threadpool(
        chats.create_snapshot,
        client=client,
        thread_id=thread_id,
        user_id=user.id,
        share_type=body.share_type,
        title=title,
        snapshot_payload=payload,
        target_message_id=target_id,
    )

    return {
        "share_id": snapshot["id"],
        "share_url": f"/share/{snapshot['id']}",
        "share_type": body.share_type,
        "title": title,
    }


@router.get(
    "/shared/{share_id}",
    response_model=SharedSnapshotResponse,
)
async def get_shared_snapshot(
    share_id: uuid.UUID,
) -> dict[str, Any]:
    """Public endpoint to fetch an immutable shared research snapshot (no authentication required)."""
    client = get_service_role_client()
    snapshot = chats.get_snapshot(client=client, share_id=share_id)
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shared research thread not found or link has expired",
        )

    return snapshot
