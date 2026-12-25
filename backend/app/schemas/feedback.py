from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator

from app.observability.store import Rating, Reason
from app.schemas.chat import ChatRequest

Token = Annotated[str, StringConstraints(min_length=16, max_length=64, pattern=r"^[\w-]+$")]
TraceId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{32}$")]


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feedback_token: Token  # came with the answer, and proves whose answer it is
    rating: Rating
    reason: Reason | None = None  # a fixed list: free text could hold personal data

    @model_validator(mode="after")
    def only_bad_answers_have_a_reason(self) -> Self:
        if self.rating == "up" and self.reason:
            raise ValueError("a good rating has no reason")
        return self


class FeedbackSaved(BaseModel):
    trace_id: str
    rating: Rating
    reason: Reason | None
    revision: int
    changed: bool  # False if the same opinion was already saved


class CandidateRequest(ChatRequest):
    """The user sends the question again on purpose, because traces do not keep it."""

    feedback_token: Token


class CandidateSaved(BaseModel):
    trace_id: str
    status: Literal["proposed", "accepted", "dismissed"]
