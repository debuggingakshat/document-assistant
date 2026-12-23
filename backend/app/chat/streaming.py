"""Streaming utilities and response generation for AI SDK."""

import json
from typing import Any


def format_ai_sdk_text_part(delta: str) -> str:
    """Format a text delta into an AI SDK data stream line (prefix 0:)."""
    return f"0:{json.dumps(delta)}\n"


def format_ai_sdk_data_part(data: Any) -> str:
    """Format arbitrary structured data into an AI SDK data stream line (prefix 2:)."""
    return f"2:[{json.dumps(data)}]\n"


def format_ai_sdk_status_part(
    stage: str,
    message: str,
    title: str | None = None,
    technical_details: dict[str, Any] | None = None,
) -> str:
    """Format detailed pipeline progress status event for the frontend live indicator."""
    payload: dict[str, Any] = {
        "type": "status",
        "stage": stage,
        "message": message,
    }
    if title:
        payload["title"] = title
    if technical_details:
        payload["technical_details"] = technical_details

    return format_ai_sdk_data_part(payload)


def format_ai_sdk_finish_part(finish_reason: str = "stop") -> str:
    """Format a finish part into an AI SDK data stream line (prefix d:)."""
    payload = {
        "finishReason": finish_reason,
        "usage": {"promptTokens": 0, "completionTokens": 0},
    }
    return f"d:{json.dumps(payload)}\n"
