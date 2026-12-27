"""Shared retry timing for interactive Gemini requests."""

from collections.abc import Mapping


def retry_delay(
    headers: Mapping[str, str] | None, body: object, default: float | None = None
) -> float | None:
    """Only retry short explicit quota waits. Leave longer cooldowns to the user."""
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    delay = headers.get("retry-after")
    if delay is None and isinstance(body, dict):
        error = body.get("error", body)
        if not isinstance(error, dict):
            return default
        details = [error]
        if isinstance(error.get("details"), list):
            details.extend(error["details"])
        for detail in details:
            if isinstance(detail, dict) and "retryDelay" in detail:
                delay = str(detail["retryDelay"]).removesuffix("s")
                break
    if delay is None:
        return default
    try:
        seconds = float(delay)
    except ValueError:
        return None
    return seconds if 0 <= seconds <= 5 else None
