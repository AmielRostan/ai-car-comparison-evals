"""File format for data/golden/golden_dataset.json."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class VariantReference(StrictModel):
    """Exact vehicle identity; every component is required."""

    model_slug: str = Field(min_length=1)
    generation: str = Field(min_length=1)
    model_year: int
    engine: str = Field(min_length=1)
    trim: str = Field(min_length=1)
    market_code: Literal["AR"]


class GoldenCase(StrictModel):
    case_key: str = Field(min_length=1)
    category: str = Field(min_length=1)
    split: Literal["calibration", "test"]
    language: str = Field(min_length=2)
    question: str = Field(min_length=1)
    expected_behavior: Literal["answer", "abstain", "clarify"]
    reference_answer: str | None = None
    variants: list[VariantReference] = []
    evidence_urls: list[str] = []
    status: Literal["draft", "approved", "retired"] = "draft"
    approved_by: str | None = None
    approved_at: str | None = None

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
