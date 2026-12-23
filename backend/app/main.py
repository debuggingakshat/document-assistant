import asyncio
import time
from threading import Lock
from typing import Annotated
from uuid import uuid4

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send
from structlog.contextvars import bound_contextvars

from app.api.chat import router as chat_router
from app.assistant.model import MODEL_ALIASES
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.config import settings
from app.database.engine import get_default_engine
from app.logging import get_logger, setup_logging

if not settings.gemini_keys() or settings.llm_model not in MODEL_ALIASES:
    raise ValueError("Configure a Gemini key and a supported LLM_MODEL before starting the API.")

setup_logging()
logger = get_logger("app.main")

app = FastAPI(title="Document Assistant")


class RequestSizeLimit:
    """Count actual bytes as FastAPI reads the body, including chunked uploads."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        remaining = 128 * 1024

        async def limited_receive() -> Message:
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Request too large")
            return message

        await self.app(
            scope, limited_receive if scope["type"] == "http" else receive, send
        )


@app.exception_handler(RequestValidationError)
async def invalid_request(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # Validation errors can contain the entire submitted payload.
    return JSONResponse({"detail": "Invalid request"}, status_code=422)


app.add_middleware(RequestSizeLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    expose_headers=["X-Request-ID"],
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


class RequestLog:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid4().hex
        scope["request_id"] = request_id
        start = time.perf_counter()
        status = 500
        finished = False

        async def respond(message: Message) -> None:
            nonlocal status, finished
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = request_id
                if "authorization" in Request(scope).headers:
                    headers["Cache-Control"] = "no-store"
            await send(message)
            if message["type"] == "http.response.body" and not message.get("more_body"):
                finished = True

        with bound_contextvars(request_id=request_id):
            try:
                await self.app(scope, receive, respond)
            except Exception as exc:
                logger.error("http_request_failed", error_type=type(exc).__name__)
                raise
            finally:
                route = getattr(scope.get("route"), "path", "unmatched")
                if status >= 400 or route not in ("/health", "/healthz", "/ready"):
                    logger.info(
                        "http_request_ended",
                        method=scope["method"],
                        path=route,
                        status=status,
                        finished=finished,
                        duration_ms=round((time.perf_counter() - start) * 1000, 2),
                    )


app.add_middleware(RequestLog)


@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"detail": "Internal server error"},
        status_code=500,
        headers={
            "X-Request-ID": request.scope["request_id"],
            "Cache-Control": "no-store",
        },
    )


app.include_router(chat_router)


@app.get("/")
async def root() -> dict[str, str]:
    return {
        "service": "Document Assistant Backend API",
        "status": "online",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
@app.get("/healthz")
async def health() -> dict[str, str]:
    return {"status": "ok"}


_probe_lock = Lock()


def _database_ready() -> bool:
    # A timed-out worker may still be waiting for a connection.
    if not _probe_lock.acquire(blocking=False):
        return False
    try:
        with get_default_engine().connect() as connection:
            return connection.exec_driver_sql("SELECT 1").scalar_one() == 1
    finally:
        _probe_lock.release()


@app.get("/ready")
async def readiness() -> JSONResponse:
    try:
        ready = await asyncio.wait_for(asyncio.to_thread(_database_ready), timeout=3)
    except (TimeoutError, SQLAlchemyError) as exc:
        logger.warning("database_probe_failed", error_type=type(exc).__name__)
        ready = False
    return JSONResponse(
        {"status": "ready" if ready else "unavailable"},
        status_code=200 if ready else 503,
        headers={"Cache-Control": "no-store"},
    )


@app.get("/me")
async def me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Test endpoint — returns the authenticated user's id and email."""
    return {"id": str(user.id), "email": user.email}


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
