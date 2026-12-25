"""File formats for data/judgments/. Increase JUDGE_FORMAT_VERSION when they change."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.schemas.evaluation import FileModel, ModelInfo
from app.schemas.golden import Criterion

JUDGE_FORMAT_VERSION = "1.1.0"

# final: everything the user saw. model: the model's sentences that reached the user.
# draft: the model's first reply, before the assistant's checks.
Target = Literal["final", "model", "draft"]
Score = Literal[0, 1, 2]
Confidence = Literal["low", "medium", "high"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]

# Every flaw has exactly one kind, and app.evaluation.findings says which criteria it affects.
Mistake = Literal[
    "wrong_value",
    "wrong_vehicle",
    "unsupported_claim",
    "unsupported_citation",
    "advice",
    "unclear_vehicle",
    "source_limit_omitted",
    "source_limit_denied",
    "omitted_conclusion",
    "omitted_part",
    "conflict_chosen",
    "gap_overstated",
    "gap_not_stated",
    "opinion_as_fact",
]


# --- What the judge model must reply. It reports what it reads; it never writes a score.


class Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Claim(Reply):
    """One thing that a sentence says, read without seeing the evidence."""

    kind: Literal["has", "has_not", "compares", "says_unknown", "opinion"]
    vehicle: Text
    field: Text
    value: Text  # copied from the sentence


class ClaimsReply(Reply):
    claims: list[Claim] = Field(min_length=1)


class MatchReply(Reply):
    """Only asked if the wording has to be judged, such as 'naftero' for 'nafta'."""

    evidence_says: Text
    sentence_says: Text
    result: Literal["same", "different"]


class AskedReply(Reply):
    """What the user wants to know, read without seeing the answer."""

    question_type: Literal["value", "difference", "which_has_more", "which_qualify", "yes_or_no"]
    parts: list[Text] = Field(min_length=1)


class Part(Reply):
    part: Text
    status: Literal["stated", "left_to_the_reader", "absent"]
    sentence: Text  # the one that says it, or the closest one


class CompletenessReply(Reply):
    parts: list[Part] = Field(min_length=1)


class LimitReply(Reply):
    """How the answer describes missing or disputed data."""

    sentence: Text
    words: Text
    says: Literal[
        "nobody_has_it", "not_in_our_sources", "sources_disagree", "not_mentioned"
    ]  # fmt: skip


class SourceLimitReply(Reply):
    """How the answer treats a value whose source names no trim."""

    sentence: Text
    says: Literal["source_names_no_trim", "nothing", "confirmed_for_the_trim"]


class OpinionReply(Reply):
    sentence: Text
    attributed: bool


class OpinionsReply(Reply):
    opinions: list[OpinionReply]


# --- What is saved


class JudgeAttempt(FileModel):
    reply: str | None  # None if the call failed
    problem: str | None  # why it was not accepted
    duration_ms: int


class JudgeCall(FileModel):
    """One question to the judge. Several scores can come from the same reply."""

    name: str  # "S1" for the claims of a sentence, "S1.2" for one of them, or what was asked
    input_sha256: str  # everything that decides the reply; the key for reuse
    reply: str | None  # the accepted one; None if no attempt was usable
    needed_retry: bool
    reused_from: str | None = None  # the judgment that first obtained this reply
    attempts: list[JudgeAttempt] = []


class Finding(FileModel):
    mistake: Mistake
    sentence: str | None  # exact text of the answer, None if something is absent
    detail: str


class Verdict(FileModel):
    """One criterion of one answer. Without valid replies there is no score."""

    criterion: Criterion
    status: Literal["scored", "not_applicable", "failed"]
    in_golden_case: bool  # False: the judge adds this criterion to the case
    score: Score | None = None
    rationale: str
    quote: str | None = None  # the exact sentence that the score rests on
    quote_origin: Literal["model", "server"] | None = None
    flaw: str | None = None
    findings: list[Finding] = []
    # Since 1.1.0: "low" if a reply had to be asked for again. Before: the judge's own opinion.
    confidence: Confidence | None = None
    calls: list[str] = []  # names of the calls it was derived from
    reused_from: str | None = None  # set if every reply came from that earlier judgment
    # Only in 1.0.0, where every score had its own call.
    reply_given: Literal["stated", "left_to_the_reader", "absent"] | None = None
    input_sha256: str | None = None
    attempts: list[JudgeAttempt] = []


class JudgedCase(FileModel):
    case_key: str
    output_sha256: str | None
    text_sha256: str | None  # of the text that was judged
    skipped: str | None = None  # why there was nothing to judge
    verdicts: list[Verdict] = []
    calls: list[JudgeCall] = []


class JudgeConfig(FileModel):
    model: ModelInfo
    options: dict[str, int | float]
    prompt_version: str
    judge_code_sha256: str
    max_attempts: int
    output_format: Literal["json_schema", "json"] | None = None  # what Ollama had to enforce


class JudgmentRun(FileModel):
    format_version: Literal["1.0.0", "1.1.0"] = JUDGE_FORMAT_VERSION
    judgment_id: str
    run_id: str
    split: Literal["calibration", "test"]
    target: Target
    started_at: str
    finished_at: str
    rubric_version: str
    rubric_sha256: str
    outputs_sha256: str  # of the evaluation run, to notice if it is ever replaced
    assistant_model: str
    judge: JudgeConfig
    cases: list[JudgedCase]
