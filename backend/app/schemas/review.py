from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ReviewStatus = Literal["unreviewed", "verified", "rejected"]
Decision = Literal["verified", "rejected", "reopened"]


class Model(BaseModel):
    """A vehicle family. It may have no variant with evidence yet."""

    slug: str
    name: str


class Variant(BaseModel):
    id: int
    model_slug: str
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
    publisher: str | None
    market_code: str
    content_sha256: str | None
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
    unit: str | None
    original_text: str | None
    original_unit: str | None
    page_number: int | None
    source_locator: str | None
    source_excerpt: str | None
    extraction_method: Literal["pdf_text", "image_transcription"] | None
    extraction_note: str | None = Field(description="Internal. Never shown by the assistant.")
    condition: str | None = Field(
        description="Printed by the source. The assistant shows it with the value once verified."
    )
    review_status: ReviewStatus
    reviewed_by: str | None
    reviewed_at: str | None
    review_reason: str | None
    conflicts: list[Conflict]
    individual_reasons: list[str] = Field(
        description="Why this pending claim cannot be verified together with others."
    )
    history: list[DecisionRecord]


class MissingField(BaseModel):
    """A field the source does not give. It has no value and cannot be reviewed."""

    variant_id: int
    source_id: int
    spec_key: str
    label: str
    explanation: str | None


class ReviewQueue(BaseModel):
    models: list[Model]
    variants: list[Variant]
    sources: list[Source]
    specifications: list[Specification]
    missing_fields: list[MissingField]


class DecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision
    version: str
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class ClaimSeen(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int
    version: str


class BatchRequest(BaseModel):
    """Verify exactly these claims of one variant. There is no way to ask for 'all'."""

    model_config = ConfigDict(extra="forbid")

    key: Annotated[str, StringConstraints(pattern=r"^[0-9A-Za-z-]{16,64}$")]
    variant_id: int
    claims: list[ClaimSeen] = Field(min_length=1, max_length=50)
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)] | None = None


class BatchResult(BaseModel):
    verified: int
    repeated: bool = Field(description="This batch had been recorded before. Nothing changed now.")


class ReviewerIdentity(BaseModel):
    name: str
