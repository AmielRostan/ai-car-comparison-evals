from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.research.mappings import MappingEvidence

MappingStatus = Literal["pending", "approved", "rejected"]
MappingChoice = Literal["approved", "rejected", "reversed"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]


class MappingClaim(BaseModel):
    """A value of the sheet, as the research read it."""

    spec_key: str
    label: str
    value: str
    original_text: str | None
    original_unit: str | None
    page_number: int | None
    source_locator: str | None
    extraction_method: str | None
    note: str | None
    held_because: str | None = Field(description="Stays out even if the mapping is approved.")


class MappingSource(BaseModel):
    title: str
    publisher: str
    url: str
    published: str | None
    published_basis: str | None
    market_basis: str
    content_sha256: str
    has_local_copy: bool
    caveats: list[str]


class ReviewerEvidence(BaseModel):
    """What the reviewer read on a page that the research could not open."""

    url: str
    quote: str


class MappingDecision(BaseModel):
    decision: MappingChoice
    reviewer: str
    decided_at: str
    reason: str | None
    reviewer_evidence: ReviewerEvidence | None
    effect: str


class Dependents(BaseModel):
    """Claims in the main database that exist because of this mapping."""

    pending: int = 0
    verified: int = 0
    rejected: int = 0


class Mapping(BaseModel):
    id: str
    version: str = Field(description="Send back with a decision to prove what was on screen.")
    status: MappingStatus
    model_slug: str
    model: str
    model_year: int
    trim: str
    engine: str | None
    transmission: str | None
    confidence: Literal["low", "medium", "high"]
    needs_evidence: bool = Field(description="Nothing that was read states this model year.")
    rationale: str
    uncertainties: list[str]
    evidence: list[MappingEvidence]
    source: MappingSource
    claims: list[MappingClaim]
    dependents: Dependents
    history: list[MappingDecision]


class ModelCounts(BaseModel):
    slug: str
    model: str
    imported: int = 0
    pending: int = 0
    verified: int = 0
    rejected: int = 0
    quarantined: int = 0


class QuarantinedClaim(BaseModel):
    model: str
    variant: str
    label: str
    value: str
    reason: str


class MappingOverview(BaseModel):
    claims_available: bool = Field(description="False if the research database is not here.")
    counts: list[ModelCounts]
    mappings: list[Mapping]
    quarantined: list[QuarantinedClaim]


class MappingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: MappingChoice
    version: str
    reason: ShortText | None = None
    evidence_url: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, max_length=1000, pattern=r"^https?://[^\s/]+/\S*$"
            ),
        ]
        | None
    ) = None
    evidence_quote: ShortText | None = None


class MappingResult(BaseModel):
    status: MappingStatus
    changed: bool = Field(description="False if the mapping was already in this state.")
    effect: str
