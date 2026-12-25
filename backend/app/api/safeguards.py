"""Request limits, safe validation errors and the guardrail log, applied to the whole app."""

import logging
import time

from fastapi import FastAPI, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.middleware.base import RequestResponseEndpoint

from app.chat.guardrails import Decision, log_decision, logger
from app.observability.tracing import span, start_trace

MAX_BODY_BYTES = 64 * 1024
CHAT_PATH = "/api/v1/chat"
TRACE_HEADER = "X-Trace-Id"
INVALID_QUESTION = "La pregunta debe ser un texto de entre 3 y 500 caracteres."


def _rejected(request: Request, reason: str, started: float) -> dict[str, str]:
    """Log and trace a refused question. Returns the header that names the trace."""
    if request.url.path != CHAT_PATH:
        return {}
    elapsed = round((time.perf_counter() - started) * 1000, 2)
    with start_trace("chat_request", "chat", request.app.state.traces) as trace:
        with span("input_guardrails") as step:
            step.set(category="invalid_request", action="reject", reason=reason, count=1)
            step.set(model_skipped=True, guard_latency_ms=elapsed)
            step.fail("invalid_request", "rejected")
        trace.root.fail("invalid_request", "rejected")
        log_decision(
            trace.trace_id, Decision("input", "invalid_request", "reject", reason, elapsed, True)
        )
    return {TRACE_HEADER: trace.trace_id}


async def limit_body(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Refuse a large body from its headers, before reading it."""
    started = time.perf_counter()
    if "transfer-encoding" in request.headers:  # the size is not declared
        headers = _rejected(request, "size_not_declared", started)
        return JSONResponse(
            {"detail": "Content-Length is required."}, status.HTTP_411_LENGTH_REQUIRED, headers
        )
    length = request.headers.get("content-length", "0")
    if not length.isdecimal() or int(length) > MAX_BODY_BYTES:
        headers = _rejected(request, "body_too_large", started)
        return JSONResponse({"detail": "The request is too large."}, 413, headers)
    return await call_next(request)


async def explain_invalid(request: Request, error: RequestValidationError) -> JSONResponse:
    """Like FastAPI's own answer, but without sending the input back."""
    started = time.perf_counter()
    problems = [{key: e[key] for key in ("type", "loc", "msg")} for e in error.errors()]
    headers = _rejected(request, problems[0]["type"], started)
    detail = INVALID_QUESTION if request.url.path == CHAT_PATH else problems
    return JSONResponse({"detail": detail}, 422, headers)


def install(app: FastAPI) -> None:
    app.middleware("http")(limit_body)
    app.add_exception_handler(RequestValidationError, explain_invalid)
    if not logger.handlers:  # uvicorn configures only its own loggers
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
