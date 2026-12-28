from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    SerializerFunctionWrapHandler,
    StringConstraints,
    field_validator,
    model_serializer,
)

from app.schemas.listing import ListingResults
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
    "listing",  # asking prices: not current, not a valuation, not comparable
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
    # Printed by the source next to the value, such as "sin espejos". Never a reviewer's note.
    condition: str | None = None

    @model_serializer(mode="wrap")
    def _omit_no_condition(self, handler: SerializerFunctionWrapHandler) -> dict:
        """Answers saved before this field existed must keep their hash."""
        data = handler(self)
        if self.condition is None:
            data.pop("condition", None)
        return data

    @property
    def stated(self) -> str:
        """The value as it has to be told."""
        return f"{self.value} ({self.condition})" if self.condition else self.value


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
    in_table: bool = False  # already a cell of the comparison, so it is not shown again

    @model_serializer(mode="wrap")
    def _omit_not_in_table(self, handler: SerializerFunctionWrapHandler) -> dict:
        """Answers saved before tables existed must keep their hash."""
        data = handler(self)
        if not self.in_table:
            data.pop("in_table", None)
        return data


class ComparisonCell(BaseModel):
    text: str | None  # None: nobody verified a value, for the reason in `kind`
    kind: EvidenceKind
    citations: list[int]


class ComparisonRow(BaseModel):
    label: str
    cells: list[ComparisonCell]  # one for each column


class Comparison(BaseModel):
    columns: list[str]  # exact vehicles, with their trims
    rows: list[ComparisonRow]


class ChatWarning(BaseModel):
    kind: WarningKind
    message: str


class Generation(BaseModel):
    """How the answer was produced, for later evaluation."""

    # model: it worded every fact. mixed: the server added some. fallback: its text was
    # refused. no_model: there was no verified fact to word. guarded: the question looked like
    # an attack, so the server worded the facts. table: three or more vehicles are compared in a
    # table, which leaves nothing for the model to word. listings: only adverts, which it never sees.
    mode: Literal["model", "mixed", "fallback", "no_model", "guarded", "table", "listings"]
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
    comparison: Comparison | None = None
    listings: ListingResults | None = None  # observed adverts, never part of `evidence`

    @model_serializer(mode="wrap")
    def _omit_no_comparison(self, handler: SerializerFunctionWrapHandler) -> dict:
        data = handler(self)
        if self.comparison is None:
            data.pop("comparison", None)
        if self.listings is None:
            data.pop("listings", None)
        return data


class ChatReply(ChatResponse):
    """What the API returns. Saved evaluation runs hold a ChatResponse, whose hash must not change."""

    trace_id: str
    feedback_token: str | None  # None if the trace could not be saved, so nothing can be rated


class CoveredModel(BaseModel):
    model: str
    model_year: int
    trims: list[str]


class Coverage(BaseModel):
    """What the assistant can talk about today: vehicles with a value that a person verified."""

    vehicles: list[CoveredModel]
    listings: int  # observed adverts, without duplicates
    examples: list[str]
