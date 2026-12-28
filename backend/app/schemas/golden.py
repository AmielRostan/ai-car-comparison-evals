"""File format for data/golden/golden_dataset.json."""

from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    model_serializer,
    model_validator,
)

Category = Literal[
    "specification_lookup",
    "variant_comparison",
    "multi_fact",
    "missing_evidence",
    "contradictory_sources",
    "wrong_variant_trap",
]
# The criteria of docs/evaluation-rubric.md.
Criterion = Literal[
    "factual_accuracy",
    "groundedness",
    "variant_specificity",
    "fact_opinion_separation",
    "uncertainty_handling",
    "completeness",
]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VariantReference(StrictModel):
    """Exact vehicle identity; every component is required."""

    model_slug: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    model_year: int
    engine: str = Field(min_length=1)
    transmission: str = Field(min_length=1)
    trim: str = Field(min_length=1)
    market_code: Literal["AR"]


class EvidenceReference(StrictModel):
    """One database claim, identified by content because row ids are not portable."""

    role: Literal["fact", "disputed", "missing"]
    model_slug: str = Field(min_length=1)
    trim: str = Field(min_length=1)
    spec_key: str = Field(min_length=1)
    value: str | None = None  # normalized, as shown on the review screen
    source_url: str = Field(min_length=1)
    page_number: int | None = Field(default=None, gt=0)
    # 'model' = the source gives the value for the model without naming a trim.
    scope: Literal["trim", "model"] = "trim"

    @model_validator(mode="after")
    def only_gaps_lack_a_value(self) -> Self:
        located = self.value is not None and self.page_number is not None
        empty = self.value is None and self.page_number is None
        if not (empty if self.role == "missing" else located):
            raise ValueError("facts and disputed claims need a value and page; gaps have neither")
        return self


class Difference(StrictModel):
    """A subtraction used in the reference answer, so its result can be checked."""

    minuend: float
    subtrahend: float
    result: float


class CaseCriterion(StrictModel):
    criterion: Criterion
    expectation: str = Field(min_length=1)


class PreviousApproval(StrictModel):
    """The approval that a revision ended. The hash finds the old text in a run's snapshot."""

    dataset_version: str
    approved_by: str
    approved_at: str
    approved_content_sha256: str


class Revision(StrictModel):
    """Why an approved case was changed."""

    revised_at: str
    revised_by: str
    reason: str = Field(min_length=1)
    previous_approval: PreviousApproval


class GoldenCase(StrictModel):
    case_key: str = Field(min_length=1)
    category: Category
    split: Literal["calibration", "test"]
    language: str = Field(min_length=2)
    question: str = Field(min_length=1)
    expected_behavior: Literal["answer", "abstain", "clarify"]
    reference_answer: str | None = None
    variants: list[VariantReference] = []
    evidence_urls: list[str] = []
    evidence: list[EvidenceReference] = []
    differences: list[Difference] = []
    criteria: list[CaseCriterion] = []
    purpose: str | None = None  # what the case tests, for the reviewer
    drafted_by: str | None = None
    revisions: list[Revision] = []
    status: Literal["draft", "approved", "retired"] = "draft"
    approved_by: str | None = None
    approved_at: str | None = None
    approved_content_sha256: str | None = None  # shows whether the case was edited afterwards

    @model_serializer(mode="wrap")
    def _omit_no_revisions(self, handler: SerializerFunctionWrapHandler) -> dict:
        """Cases that were never revised keep their text and the hash of their approval."""
        data = handler(self)
        if not self.revisions:
            data.pop("revisions", None)
        return data

    @model_validator(mode="after")
    def approved_cases_are_complete(self) -> Self:
        if self.status != "approved":
            return self
        if not (self.reference_answer and self.approved_by and self.approved_at):
            raise ValueError("approved cases need reference_answer, approved_by and approved_at")
        if self.expected_behavior == "answer" and not self.evidence_urls:
            raise ValueError("approved 'answer' cases need at least one evidence URL")
        return self


class GoldenDataset(StrictModel):
    dataset_version: str
    rubric_version: str
    cases: list[GoldenCase]

    @model_validator(mode="after")
    def case_keys_are_unique(self) -> Self:
        keys = [case.case_key for case in self.cases]
        if len(keys) != len(set(keys)):
            raise ValueError("case_key values must be unique")
        return self
