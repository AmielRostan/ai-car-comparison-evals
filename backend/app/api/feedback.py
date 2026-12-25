from fastapi import APIRouter, HTTPException, Request, status

from app.observability.store import StoreError, UnknownAnswer
from app.schemas.feedback import (
    CandidateRequest,
    CandidateSaved,
    FeedbackRequest,
    FeedbackSaved,
    TraceId,
)

router = APIRouter(prefix="/feedback", tags=["feedback"])


def _refuse(error: StoreError) -> HTTPException:
    unknown = isinstance(error, UnknownAnswer)
    code = status.HTTP_404_NOT_FOUND if unknown else status.HTTP_409_CONFLICT
    return HTTPException(code, str(error))


@router.put("/{trace_id}")
def put_feedback(trace_id: TraceId, body: FeedbackRequest, request: Request) -> FeedbackSaved:
    """Rate one answer, or correct the rating. Sending the same again changes nothing."""
    try:
        revision, changed = request.app.state.traces.rate(
            trace_id, body.feedback_token, body.rating, body.reason
        )
    except StoreError as error:
        raise _refuse(error) from None
    return FeedbackSaved(
        trace_id=trace_id,
        rating=body.rating,
        reason=body.reason,
        revision=revision,
        changed=changed,
    )


@router.put("/{trace_id}/candidate")
def put_candidate(trace_id: TraceId, body: CandidateRequest, request: Request) -> CandidateSaved:
    """Propose a badly rated answer as a future evaluation case. A person decides later."""
    try:
        state = request.app.state.traces.propose(trace_id, body.feedback_token, body.question)
    except StoreError as error:
        raise _refuse(error) from None
    return CandidateSaved(trace_id=trace_id, status=state)
