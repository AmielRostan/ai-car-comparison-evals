from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from app.wording import strip_invisible

EvidenceKind = Literal["fact", "disputed", "pending", "missing"]
WarningKind = Literal[
    "missing",
    "disputed",
    "pending",
    "no_trim",
    "not_covered",
    "premise",
    "fallback",
    "guardrail",
]


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]

    @field_validator("question", mode="before")
    @classmethod
    def visible_text_only(cls, value: object) -> object:
        return strip_invisible(value) if isinstance(value, str) else value


class ChatVariant(BaseModel):
    id: int
    model: str
    model_year: int
    trim: str
    label: str


class EvidenceClaim(BaseModel):
    value: str
    review_status: Literal["unreviewed", "verified"]
    source_id: int
    source_title: str
    source_url: str | None
    page_number: int | None
    names_no_trim: bool


class Evidence(BaseModel):
    """What the database holds about one field of one or more variants."""

    id: str
    kind: EvidenceKind
    spec_key: str
    label: str
    variant_ids: list[int]
    claims: list[EvidenceClaim]


class Citation(BaseModel):
    number: int
    source_id: int
    source_title: str
    source_url: str | None
    page_number: int | None


class Statement(BaseModel):
    text: str
    origin: Literal["model", "system"]
    citations: list[int]


class ChatWarning(BaseModel):
    kind: WarningKind
    message: str


class Generation(BaseModel):
    """How the answer was produced, for later evaluation."""

    # model: it worded every fact. mixed: the server added some. fallback: its text was
    # refused. no_model: there was no verified fact to word. guarded: the question looked like
    # an attack, so the server worded the facts.
    mode: Literal["model", "mixed", "fallback", "no_model", "guarded"]
    model: str | None
    attempts: int
    rejected: list[list[str]]  # problems found in each refused attempt
    duration_ms: int


class ChatResponse(BaseModel):
    answer: str
    statements: list[Statement]
    citations: list[Citation]
    variants: list[ChatVariant]
    evidence: list[Evidence]
    warnings: list[ChatWarning]
    generation: Generation


class ChatReply(ChatResponse):
    """What the API returns. Saved evaluation runs hold a ChatResponse, whose hash must not change."""

    trace_id: str
    feedback_token: str | None  # None if the trace could not be saved, so nothing can be rated
