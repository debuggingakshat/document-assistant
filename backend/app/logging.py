"""Structured logging configuration using structlog for production observability."""

import logging
import sys

import structlog


def _safe_record(record: logging.LogRecord) -> bool:
    # SDKs may include credentials, complete URLs or request bodies even at INFO.
    if record.name.split(".")[0] in {
        "httpx",
        "httpx2",
        "httpcore",
        "google",
        "openai",
        "pydantic_ai",
        "supabase",
        "postgrest",
        "gotrue",
        "supabase_auth",
        "urllib3",
        "sqlalchemy",
    }:
        if record.levelno < logging.WARNING:
            return False
        record.msg = "%s reported %s"
        record.args = (record.name, record.levelname)
    if record.exc_info:
        record.msg = "Unhandled exception in %s (%s)"
        record.args = (
            record.name,
            record.exc_info[0].__name__ if record.exc_info[0] else "unknown",
        )
        record.exc_info = None
        record.exc_text = None
    return True


def setup_logging() -> None:
    """Configure structlog and standard library logging for Meridian Research backend."""
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stdout,
        level=logging.INFO,
        force=True,
    )

    for handler in logging.getLogger().handlers:
        handler.addFilter(_safe_record)
    # Uvicorn owns separate handlers. Our middleware already logs route templates.
    logging.getLogger("uvicorn.access").disabled = True
    logging.getLogger("uvicorn.error").addFilter(_safe_record)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.dev.ConsoleRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.BoundLogger:
    """Return a configured structlog bound logger."""
    return structlog.get_logger(name)
