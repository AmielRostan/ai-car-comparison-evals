from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ReviewStatus = Literal["unreviewed", "verified", "rejected"]
Decision = Literal["verified", "rejected", "reopened"]


class Variant(BaseModel):
    id: int
    model: str
    generation: str
    model_year: int
    engine: str
    transmission: str
    trim: str
    market_code: str


class Source(BaseModel):
    id: int
    title: str | None
    file_name: str | None
    url: str | None
    captured_at: str
    caveats: list[str]


class DecisionRecord(BaseModel):
    decision: Decision
    reviewer: str
    decided_at: str
    reason: str | None
    value_seen: str


class Conflict(BaseModel):
    specification_id: int
    value: str
    page_number: int | None
    review_status: ReviewStatus


class Specification(BaseModel):
    id: int
    version: str = Field(description="Send back with a decision to prove what was on screen.")
    variant_id: int
    source_id: int
    spec_key: str
    label: str
    value: str
    original_text: str | None
    original_unit: str | None
    page_number: int | None
    source_locator: str | None
    source_excerpt: str | None
    extraction_method: Literal["pdf_text", "image_transcription"] | None
    extraction_note: str | None
    review_status: ReviewStatus
    reviewed_by: str | None
    reviewed_at: str | None
    review_reason: str | None
    conflicts: list[Conflict]
    history: list[DecisionRecord]


class MissingField(BaseModel):
    """A field the source does not give. It has no value and cannot be reviewed."""

    variant_id: int
    source_id: int
    spec_key: str
    label: str
    explanation: str | None


class ReviewQueue(BaseModel):
    variants: list[Variant]
    sources: list[Source]
    specifications: list[Specification]
    missing_fields: list[MissingField]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    version: str
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class ReviewerIdentity(BaseModel):
    name: str
