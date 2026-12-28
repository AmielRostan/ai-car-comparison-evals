import secrets
from contextlib import closing

from fastapi import APIRouter, HTTPException, Request, Response, status

from app.api.safeguards import TRACE_HEADER
from app.chat.coverage import read_coverage
from app.chat.guardrails import public_view
from app.chat.ollama import LanguageModelError, LanguageModelTimeout
from app.chat.service import answer_question
from app.db.database import connect_read_only
from app.evaluation.runner import output_sha256
from app.observability.tracing import start_trace
from app.schemas.chat import ChatReply, ChatRequest, Coverage

router = APIRouter(tags=["assistant"])


@router.get("/chat/coverage")
def get_coverage(request: Request) -> Coverage:
    """Vehicles with verified values, and example questions that those values answer."""
    with closing(connect_read_only(request.app.state.db_path)) as connection:
        return read_coverage(connection)


@router.post("/chat")
def post_chat(body: ChatRequest, request: Request, http: Response) -> ChatReply:
    """Answer one question from verified evidence. Never writes to the evidence database."""
    state = request.app.state
    token = secrets.token_urlsafe(24)
    trace = None
    try:
        with start_trace("chat_request", "chat", state.traces) as trace:
            response = public_view(answer_question(state.db_path, body.question, state.llm))
            attempts = response.generation.attempts
            trace.root.set(mode=response.generation.mode, retries=max(0, attempts - 1))
            trace.response_sha256 = output_sha256(response)
            trace.allow_feedback(token, body.question)
    except LanguageModelError as error:
        slow = isinstance(error, LanguageModelTimeout)
        code = status.HTTP_504_GATEWAY_TIMEOUT if slow else status.HTTP_503_SERVICE_UNAVAILABLE
        raise HTTPException(code, str(error), {TRACE_HEADER: trace.trace_id}) from error
    http.headers[TRACE_HEADER] = trace.trace_id
    return ChatReply(
        **response.model_dump(),
        trace_id=trace.trace_id,
        feedback_token=token if trace.saved else None,
    )
