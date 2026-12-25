from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, status

from app.api.dependencies import CurrentReviewer
from app.observability.metrics import Summary, TraceDetail, TraceRow, list_traces, load_trace, summarize
from app.observability.pricing import load_pricing
from app.observability.tracing import Status, Workflow
from app.schemas.feedback import TraceId

# For reviewers only: the reasons of the guardrails would help somebody get around them.
router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


@router.get("/summary")
def get_summary(
    request: Request, reviewer: CurrentReviewer, workflow: Workflow | None = None
) -> Summary:
    return summarize(request.app.state.traces, load_pricing(), workflow)


@router.get("/traces")
def get_traces(
    request: Request,
    reviewer: CurrentReviewer,
    workflow: Workflow | None = None,
    trace_status: Annotated[Status | None, Query(alias="status")] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 25,
) -> list[TraceRow]:
    return list_traces(request.app.state.traces, workflow, trace_status, limit)


@router.get("/traces/{trace_id}")
def get_trace(trace_id: TraceId, request: Request, reviewer: CurrentReviewer) -> TraceDetail:
    found = load_trace(request.app.state.traces, trace_id)
    if found is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such trace.")
    return found
