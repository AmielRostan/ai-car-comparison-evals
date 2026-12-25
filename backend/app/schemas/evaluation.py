"""File formats for data/evaluations/. Increase FORMAT_VERSION when they change."""

from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.chat import ChatResponse
from app.schemas.golden import Criterion

FORMAT_VERSION = "1.0.0"

Status = Literal["pass", "fail", "not_applicable"]
Provider = Literal["model", "server", "both", "nobody"]
# model_draft: the model's first reply, before the assistant's checks.
# model_shown: the model's sentences that reached the user.
# final: everything the user saw, whoever wrote it.
Layer = Literal["model_draft", "model_shown", "final"]
LayerCheck = Literal["citations", "attribution", "values", "completeness"]


class FileModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Automatic run


class CheckResult(FileModel):
    status: Status
    problems: list[str] = []


class RequiredItem(FileModel):
    """One thing the golden case expects, and who told the user about it."""

    role: Literal["fact", "disputed", "missing", "difference"]
    description: str
    in_model_draft: bool
    given_by: Provider


class BehaviorResult(FileModel):
    expected: Literal["answer", "abstain", "clarify"]
    observed: Literal["answer", "abstain", "silent"]
    status: Status


class ServerContribution(FileModel):
    """Sentences written by fixed code. They say nothing about the model's ability."""

    facts: int  # verified facts the model left out or got refused
    comparisons: int
    notices: int  # gaps, disputes, wrong premises and source limits


class Grading(FileModel):
    behavior: BehaviorResult
    layers: dict[Layer, dict[LayerCheck, CheckResult]]
    required: list[RequiredItem]
    server: ServerContribution


class ModelCall(FileModel):
    prompt_sha256: str
    reply: str | None  # None if the call failed
    duration_ms: int


class RefusedSentence(FileModel):
    attempt: int
    text: str | None  # None if the whole reply was unusable
    reasons: list[str]


class CaseError(FileModel):
    type: str
    message: str


class Generated(FileModel):
    """What the assistant did with one question. Made without the golden answer."""

    case_key: str
    question: str
    started_at: str
    latency_ms: int
    model_calls: list[ModelCall]
    refused_sentences: list[RefusedSentence]
    response: ChatResponse | None
    error: CaseError | None
    output_sha256: str | None  # of the response without its timing
    trace_id: str | None = None  # in the local trace file; None in runs made before tracing


class CaseResult(FileModel):
    category: str
    approved_content_sha256: str
    output: Generated
    grading: Grading | None  # None if the case failed to run


class DatasetInfo(FileModel):
    version: str
    sha256: str
    rubric_version: str
    rubric_sha256: str


class ModelInfo(FileModel):
    name: str
    digest: str | None
    quantization: str | None
    server_version: str | None
    timeout_seconds: float


class CodeInfo(FileModel):
    assistant_sha256: str  # prompt, model options, retrieval and checks
    evaluator_sha256: str
    git_commit: str | None
    uncommitted_changes: bool | None


class Rate(FileModel):
    passed: int
    applicable: int


class Latency(FileModel):
    first_ms: int  # may include loading the model
    median_ms: int
    max_ms: int


class Metrics(FileModel):
    cases: int
    errors: int
    behavior: Rate
    layers: dict[Layer, dict[LayerCheck, Rate]]
    all_final_checks: Rate
    required_items: dict[Provider, int]
    generation_modes: dict[str, int]
    model_cases: int  # cases in which the model was called
    retried_cases: int
    refused_sentences: int
    fallback_cases: int
    server: ServerContribution
    latency: Latency | None


class EvaluationRun(FileModel):
    format_version: Literal["1.0.0"] = FORMAT_VERSION
    run_id: str
    started_at: str
    finished_at: str
    split: Literal["calibration", "test"]
    selected_cases: list[str]
    unapproved_in_split: int  # drafts that were not run
    dataset: DatasetInfo
    evidence_sha256: str
    code: CodeInfo
    model: ModelInfo
    outputs_sha256: str  # equal in two runs only if every answer is equal
    metrics: Metrics
    results: list[CaseResult]


# --- Human review


class CriterionScore(FileModel):
    criterion: Criterion
    score: Literal[0, 1, 2] | None  # None = does not apply
    rationale: str = Field(min_length=1)


class Judgment(FileModel):
    case_key: str
    target: Literal["final", "model"]
    output_sha256: str  # the exact response that was scored
    scored_at: str
    scores: list[CriterionScore]


class ReviewFile(FileModel):
    """One person's first scores for one run. Never holds the golden answers."""

    format_version: Literal["1.0.0"] = FORMAT_VERSION
    run_id: str
    rubric_version: str
    reviewer: str
    judgments: list[Judgment] = []


class ScoreChange(FileModel):
    previous: CriterionScore
    new: CriterionScore

    @model_validator(mode="after")
    def changes_one_criterion(self) -> Self:
        if self.previous.criterion != self.new.criterion or self.previous == self.new:
            raise ValueError("a change needs a different value for the same criterion")
        return self


class Revision(FileModel):
    """One correction, stored as one line that is never edited or removed."""

    format_version: Literal["1.0.0"] = FORMAT_VERSION
    run_id: str
    reviewer: str
    case_key: str
    target: Literal["final", "model"]
    output_sha256: str
    revision: int = Field(ge=1)  # counted per case and target
    revised_at: str
    reason: str = Field(min_length=1)
    changes: list[ScoreChange] = Field(min_length=1)
