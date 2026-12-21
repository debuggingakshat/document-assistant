import time
from typing import Annotated

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.chat import router as chat_router
from app.auth.dependencies import AuthenticatedUser, get_current_user
from app.config import settings
from app.logging import get_logger, setup_logging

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
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)


@app.middleware("http")
async def logging_middleware(request: Request, call_next):
    """Log incoming HTTP requests with latency tracking for observability."""
    start = time.perf_counter()
    response = await call_next(request)
    if "authorization" in request.headers:
        response.headers["Cache-Control"] = "no-store"
    duration_ms = round((time.perf_counter() - start) * 1000, 2)

    if request.url.path not in ("/health",):
        logger.info(
            "http_request_completed",
            method=request.method,
            path=getattr(request.scope.get("route"), "path", "unmatched"),
            status=response.status_code,
            duration_ms=duration_ms,
        )
    return response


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


@app.get("/me")
async def me(
    user: Annotated[AuthenticatedUser, Depends(get_current_user)],
) -> dict[str, str]:
    """Test endpoint — returns the authenticated user's id and email."""
    return {"id": str(user.id), "email": user.email}


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="127.0.0.1", port=8000)
