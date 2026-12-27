"""Chat API router for thread management and AI streaming."""

import json
import uuid
from collections.abc import AsyncGenerator
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from httpx import TimeoutException
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded
from supabase import Client

from app.assistant.model import MODEL_ALIASES, ModelConfigurationError
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.chat.orchestrator import stream_orchestrated_turn
from app.chat.streaming import format_ai_sdk_finish_part
from app.database import chats
from app.database.supabase import get_service_role_client
from app.database.turns import TurnConflict, TurnWrite
from app.logging import get_logger

logger = get_logger(__name__)
router = APIRouter(tags=["chat"])


# -----------------------------------------------------------------------------
# Schemas
# -----------------------------------------------------------------------------


class CreateThreadRequest(BaseModel):
    title: str | None = Field(default=None, max_length=500)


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


class ConfirmedShare(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]

    @field_validator("confirmed", mode="before")
    @classmethod
    def require_explicit_confirmation(cls, value: object) -> bool:
        if value is not True:
            raise ValueError("Explicit sharing confirmation required")
        return True


class SingleTurnShare(ConfirmedShare):
    share_type: Literal["single_turn"] = Field(
        validation_alias=AliasChoices("shareType", "share_type")
    )
    message_id: uuid.UUID = Field(
        validation_alias=AliasChoices("messageId", "message_id")
    )


class FullThreadShare(ConfirmedShare):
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
    share_type: Literal["single_turn", "full_thread"]
    snapshot_payload: dict[str, Any]


class ChatStreamRequest(BaseModel):
    request_id: uuid.UUID = Field(default_factory=uuid.uuid4, alias="requestId")
    confirm_edit: bool = Field(False, strict=True, alias="confirmEdit")
    last_message_id: uuid.UUID | None = Field(None, alias="lastMessageId")
    thread_id: uuid.UUID = Field(
        validation_alias=AliasChoices("threadId", "thread_id"),
    )
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    model: str | None = None
    parent_user_message_id: uuid.UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("parentUserMessageId", "parent_user_message_id"),
    )
    edit_message_id: uuid.UUID | None = Field(
        default=None,
        validation_alias=AliasChoices("editMessageId", "edit_message_id"),
    )

    model_config = ConfigDict(populate_by_name=True)

    @field_validator("model")
    @classmethod
    def validate_model(cls, model: str | None) -> str | None:
        if model is not None and model not in MODEL_ALIASES:
            raise ValueError("Unsupported model")
        return model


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
    return await run_in_threadpool(
        chats.list_threads,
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


async def _owned_thread(
    client: Client, thread_id: uuid.UUID, user_id: uuid.UUID
) -> dict[str, Any]:
    thread = await run_in_threadpool(
        chats.get_thread, client=client, thread_id=thread_id
    )
    # A caller outside the thread must not learn whether it exists.
    if thread is None or str(thread["user_id"]) != str(user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Thread not found")
    return thread


@router.patch("/threads/{thread_id}", response_model=ThreadResponse)
async def update_thread(
    thread_id: uuid.UUID,
    body: UpdateThreadRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, Any]:
    """Update a chat thread (rename, pin, archive)."""
    client = get_service_role_client()
    await _owned_thread(client, thread_id, user.id)

    kwargs: dict[str, Any] = {}
    if body.title is not None:
        kwargs["title"] = body.title.strip()
    if body.is_pinned is not None:
        kwargs["is_pinned"] = body.is_pinned
    if body.is_archived is not None:
        kwargs["is_archived"] = body.is_archived

    return await run_in_threadpool(
        chats.update_thread,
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
    await _owned_thread(client, thread_id, user.id)

    await run_in_threadpool(chats.delete_thread, client=client, thread_id=thread_id)


@router.get("/threads/{thread_id}/messages", response_model=list[MessageResponse])
async def list_thread_messages(
    thread_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Load message history for a specific thread."""
    client = get_service_role_client()
    await _owned_thread(client, thread_id, user.id)

    return await run_in_threadpool(chats.list_messages, client, thread_id)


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


def _stream_error(exc: Exception) -> str:
    if isinstance(exc, UsageLimitExceeded):
        return "This question reached the research limit. Try a narrower question."
    if isinstance(exc, (TimeoutError, TimeoutException)):
        return "The answer timed out. Try a narrower question."
    if isinstance(exc, ModelConfigurationError):
        return "The model configuration needs attention."
    if isinstance(exc, ModelHTTPError):
        if exc.status_code == 429:
            return "The model reached a rate or quota limit. Please try again later."
        if exc.status_code in {401, 403}:
            return "The provider denied model access. Check the API configuration."
        if exc.status_code == 404:
            return "The requested model is unavailable. Select another model."
        if exc.status_code >= 500:
            return "The model provider is temporarily unavailable. Please try again later."
        return "The model provider rejected the request."
    return "Unable to complete the answer. Please try again shortly."


async def _safe_stream(parts: AsyncGenerator[str, None]) -> AsyncGenerator[str, None]:
    # Once headers are sent, failures have to travel in the data stream.
    finish = None
    has_text = False
    prompt_id = answer_id = None
    try:
        async for part in parts:
            if finish is not None:
                raise ValueError("Unexpected data after finish")
            if part.startswith("d:"):
                if json.loads(part[2:]).get("finishReason") != "stop":
                    raise ValueError("Invalid finish")
                finish = part
                continue
            if part.startswith("0:"):
                delta = json.loads(part[2:])
                if not answer_id or not isinstance(delta, str):
                    raise ValueError("Invalid text delta")
                has_text |= bool(delta.strip())
            elif part.startswith("2:"):
                events = json.loads(part[2:])
                if not isinstance(events, list):
                    raise ValueError("Invalid metadata")
                for event in events:
                    if event["type"] == "user_message":
                        if prompt_id or not event.get("messageId"):
                            raise ValueError("Invalid prompt ID")
                        prompt_id = event["messageId"]
                    elif event["type"] == "model_resolved":
                        if not prompt_id or answer_id or not event.get("messageId") or event["messageId"] == prompt_id:
                            raise ValueError("Invalid answer ID")
                        answer_id = event["messageId"]
            else:
                raise ValueError("Unexpected stream part")
            yield part
        if not finish or not has_text:
            raise ValueError("Incomplete stream")
        # Delay success until producer cleanup has also succeeded.
        yield finish
    except TurnConflict:
        yield '3:"Conversation changed or already saved. Reload before continuing."\n'
        yield format_ai_sdk_finish_part("error")
    except Exception as exc:  # noqa: BLE001
        logger.error("chat_stream_failed", error_type=type(exc).__name__)
        message = _stream_error(exc)
        yield f"3:{json.dumps(message)}\n"
        yield format_ai_sdk_finish_part("error")
    finally:
        await parts.aclose()


def _prepare_prompt(
    client: Client, thread_id: uuid.UUID, target: uuid.UUID, content: str,
    body: ChatStreamRequest,
) -> tuple[list[dict[str, Any]], list[str], int]:
    edit = body.edit_message_id is not None
    rows = chats.list_messages(client, thread_id, include_citations=False)
    target_id = str(target)
    prompts = {str(row["id"]): row for row in rows if row["role"] == "user"}
    if target_id not in prompts:
        raise HTTPException(404, "Prompt not found in this thread")
    if edit and not body.confirm_edit:
        raise HTTPException(400, "Confirm replacement of this turn and later messages")
    if edit and str(rows[-1]["id"]) != str(body.last_message_id):
        raise HTTPException(409, "Conversation changed. Reload before editing.")
    if not edit and prompts[target_id]["content"].strip() != content:
        raise HTTPException(409, "Prompt changed. Reload before retrying.")

    # Late regenerations belong to their original turn, regardless of timestamp.
    earlier = {}
    current = None
    downstream = []
    seen = set()
    for row in rows:
        mid = str(row["id"])
        if row["role"] == "user":
            current = mid
            seen.add(mid)
            if target_id not in seen:
                earlier[mid] = [row]
            elif mid != target_id:
                downstream.append(mid)
        elif row["role"] == "assistant":
            metadata = row.get("ai_sdk_metadata") or {}
            parent = metadata.get("parent_user_message_id", current)
            if not isinstance(parent, str) or parent not in seen:
                raise HTTPException(409, "Cannot match an answer to its prompt")
            if parent in earlier:
                earlier[parent][1:] = [row]  # Use only the latest answer for context.
            else:
                downstream.append(mid)

    prior = [message for turn in earlier.values() for message in turn]
    return prior, downstream, len(rows)


@router.post("/chat/stream")
async def chat_stream(
    body: ChatStreamRequest,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> StreamingResponse:
    """Stream an assistant reply in AI SDK-compatible format."""
    client = get_service_role_client()

    thread = await _owned_thread(client, body.thread_id, user.id)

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
            if not all(isinstance(text, str) for text in text_parts):
                raise HTTPException(400, "Invalid message text")
            content = " ".join(text_parts).strip()

    if len(content) > 16_000:
        raise HTTPException(413, "Please shorten your message to 16,000 characters or fewer")

    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User message content cannot be empty",
        )

    target = body.edit_message_id or body.parent_user_message_id
    prior_history = None
    downstream = []
    history_size = None
    if target:
        if body.parent_user_message_id and body.parent_user_message_id != target:
            raise HTTPException(400, "Edit and parent must identify the same prompt")
        prior_history, downstream, history_size = await run_in_threadpool(
            _prepare_prompt, client, body.thread_id, target, content,
            body,
        )

    parts = stream_orchestrated_turn(
        client=client,
        thread_id=body.thread_id,
        user_content=content,
        write=TurnWrite(
            owner=user.id,
            revision=datetime.fromisoformat(thread["updated_at"]),
            request_id=body.request_id,
            edit=body.edit_message_id is not None,
            downstream=tuple(uuid.UUID(mid) for mid in downstream),
            history_size=history_size,
        ),
        current_title=thread.get("title"),
        model_name=body.model,
        parent_user_message_id=target,
        prior_history=prior_history,
        retitle=body.edit_message_id is not None and not prior_history,
    )
    return StreamingResponse(
        _safe_stream(parts),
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
    thread = await _owned_thread(client, thread_id, user.id)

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

    snapshot = await run_in_threadpool(
        chats.create_snapshot,
        client=client,
        thread_id=thread_id,
        user_id=user.id,
        share_type=body.share_type,
        title=title,
        snapshot_payload=_public_payload(turns),
        target_message_id=target_id,
    )

    return {
        "share_id": snapshot["id"],
        "share_url": f"/share/{snapshot['id']}",
        "share_type": body.share_type,
        "title": title,
    }


_PUBLIC_CITATION_FIELDS = (
    "citation_index",
    "source_url",
    "incomplete_excerpt",
    "ticker",
    "company_name",
    "fiscal_year",
    "filing_type",
    "filing_date",
    "section",
    "page",
    "snippet",
    "excerpt",
    "is_table",
)


def _public_payload(turns: list[dict[str, Any]]) -> dict[str, Any]:
    # Apply the same projection on read because older snapshots contain raw rows.
    public = []
    prompt_ids = set()
    for turn in turns:
        prompt = turn.get("user_message")
        answer = turn.get("assistant_message")
        if (
            not prompt
            or prompt.get("role") != "user"
            or not answer
            or answer.get("role") != "assistant"
        ):
            raise HTTPException(404, "Shared conversation unavailable")
        # Legacy full shares could contain multiple versions or mispaired prompts.
        prompt_id = prompt.get("id")
        metadata = answer.get("ai_sdk_metadata") or {}
        if prompt_id and (
            prompt_id in prompt_ids
            or metadata.get("parent_user_message_id", prompt_id) != prompt_id
        ):
            raise HTTPException(404, "Shared conversation unavailable")
        prompt_ids.add(prompt_id)
        answer = chats.visible_message(answer)
        citations = [
            {key: row[key] for key in _PUBLIC_CITATION_FIELDS if key in row}
            for row in answer.get("citations") or []
        ]
        public.append(
            {
                "user_message": {"role": "user", "content": prompt["content"]},
                "assistant_message": {
                    "role": "assistant",
                    "content": answer["content"],
                    "citations": citations,
                },
            }
        )
    return {"turns": public}


@router.delete("/threads/{thread_id}/shares", status_code=204)
async def revoke_thread_shares(
    thread_id: uuid.UUID,
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> None:
    """Invalidate all existing links for this owner's conversation."""
    await run_in_threadpool(
        chats.revoke_snapshots, get_service_role_client(), user.id, thread_id
    )


@router.get(
    "/shared/{share_id}",
    response_model=SharedSnapshotResponse,
)
async def get_shared_snapshot(
    share_id: uuid.UUID,
    response: Response,
) -> dict[str, Any]:
    """Public endpoint to fetch an immutable shared research snapshot (no authentication required)."""
    client = get_service_role_client()
    snapshot = await run_in_threadpool(
        chats.get_snapshot, client=client, share_id=share_id
    )
    if snapshot is None or snapshot["share_type"] not in ("single_turn", "full_thread"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Shared research thread not found or link has expired",
        )

    turns = snapshot["snapshot_payload"]["turns"]
    if snapshot["share_type"] == "single_turn":
        if len(turns) != 1:
            raise HTTPException(404, "Shared conversation unavailable")
        answer = turns[0].get("assistant_message") or {}
        if "id" in answer and answer["id"] != snapshot.get("target_message_id"):
            raise HTTPException(404, "Shared conversation unavailable")
    response.headers["Cache-Control"] = "no-store"
    return {
        "share_type": snapshot["share_type"],
        "snapshot_payload": _public_payload(turns),
    }
