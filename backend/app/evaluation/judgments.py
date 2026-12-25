"""Judges a saved run and keeps the result in data/judgments/<run>/<judgment>/.

Run folders and human scores are only read. Every judgment gets a new folder.
"""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from app.config import OllamaSettings
from app.evaluation.human import parse_rubric
from app.evaluation.judge import (
    JUDGE_FILES,
    MAX_ATTEMPTS,
    OPTIONS,
    PROMPT_VERSION,
    Judge,
    JudgeModel,
    enforces_schemas,
)
from app.evaluation.runner import EvaluationError, describe_model, output_sha256, sha256
from app.golden.validate import content_sha256
from app.observability.models import TracedJudge
from app.observability.store import TraceStore
from app.observability.tracing import start_trace
from app.schemas.evaluation import CaseResult, EvaluationRun, ModelInfo
from app.schemas.golden import GoldenCase
from app.schemas.judging import JudgeCall, JudgeConfig, JudgedCase, JudgmentRun, Target

FILE_NAME = "judgment.json"


def describe_judge(settings: OllamaSettings) -> ModelInfo:
    try:
        return describe_model(settings)
    except EvaluationError as error:
        raise EvaluationError(
            f"judge: {error}. Or choose an installed model with CAR_JUDGE_MODEL"
        ) from error


def judge_config(model: ModelInfo) -> JudgeConfig:
    code = [[f.name, f.read_text(encoding="utf-8")] for f in JUDGE_FILES]
    return JudgeConfig(
        model=model,
        options=OPTIONS,
        prompt_version=PROMPT_VERSION,
        judge_code_sha256=sha256(code),
        max_attempts=MAX_ATTEMPTS,
        output_format="json_schema" if enforces_schemas(model.server_version) else "json",
    )


def load_judgment(path: Path) -> JudgmentRun:
    return JudgmentRun.model_validate_json(path.read_text(encoding="utf-8"))


def reusable_calls(root: Path, say: Callable[[str], None]) -> dict[str, JudgeCall]:
    """Accepted replies of earlier judgments, by the hash of everything that decided them."""
    found: dict[str, JudgeCall] = {}
    for path in sorted(root.glob(f"*/*/{FILE_NAME}")):
        try:
            judgment = load_judgment(path)
        except ValueError:
            say(f"Not reusing {path}: it cannot be read")
            continue
        if not judgment.judge.model.digest:
            continue  # the same model name could mean another model
        for call in (call for case in judgment.cases for call in case.calls if call.reply):
            first = call.reused_from or judgment.judgment_id
            found.setdefault(call.input_sha256, call.model_copy(update={"reused_from": first}))
    return found


def check_run(run: EvaluationRun, cases: list[GoldenCase], rubric_text: str) -> None:
    """The saved run must still be what it was when it finished."""
    by_key = {case.case_key: case for case in cases}
    changed = [
        r.output.case_key
        for r in run.results
        if r.output.case_key not in by_key
        or content_sha256(by_key[r.output.case_key]) != r.approved_content_sha256
        or (r.output.response and output_sha256(r.output.response) != r.output.output_sha256)
    ]
    if changed:
        raise EvaluationError(f"the saved run was modified: {', '.join(changed)}")
    if sha256(rubric_text) != run.dataset.rubric_sha256:
        raise EvaluationError("the saved run was modified: rubric_snapshot.md")


def judge_run(
    run: EvaluationRun,
    cases: list[GoldenCase],
    rubric_text: str,
    llm: JudgeModel,
    model: ModelInfo,
    target: Target,
    only: list[str],
    earlier: dict[str, JudgeCall],
    progress: Callable[[str], None] = lambda line: None,
    traces: TraceStore | None = None,
) -> JudgmentRun:
    check_run(run, cases, rubric_text)
    if unknown := set(only) - set(run.selected_cases):
        raise EvaluationError(f"not in this run: {', '.join(sorted(unknown))}")
    rubric_version, _ = parse_rubric(rubric_text)
    config = judge_config(model)
    judge = Judge(TracedJudge(llm), config, earlier)
    by_key = {case.case_key: case for case in cases}
    started = datetime.now(UTC)
    slug = re.sub(r"[^\w.]+", "-", model.name)
    judgment_id = f"{started:%Y%m%dT%H%M%SZ}-{target}-{slug}"

    def judge_one(result: CaseResult) -> JudgedCase:
        """One trace per answer, linked to the trace in which the assistant wrote it."""
        key = result.output.case_key
        with start_trace(
            "judge_case",
            "judge",
            traces,
            run_id=run.run_id,
            judgment_id=judgment_id,
            case_key=key,
            origin_trace_id=result.output.trace_id,
        ) as trace:
            case = judge.judge_case(by_key[key], result, target, progress)
            trace.response_sha256 = case.output_sha256
            failed = sum(v.status == "failed" for v in case.verdicts)
            trace.root.set(
                calls=len(case.calls),
                reused_calls=sum(c.reused_from is not None for c in case.calls),
                retries=sum(max(0, len(c.attempts) - 1) for c in case.calls),
                failed_scores=failed,
            )
            if failed:
                trace.root.fail("no_usable_reply")
        return case

    judged = [judge_one(r) for r in run.results if not only or r.output.case_key in only]
    return JudgmentRun(
        judgment_id=judgment_id,
        run_id=run.run_id,
        split=run.split,
        target=target,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
        rubric_version=rubric_version,
        rubric_sha256=run.dataset.rubric_sha256,
        outputs_sha256=run.outputs_sha256,
        assistant_model=run.model.name,
        judge=config,
        cases=judged,
    )


def save_judgment(root: Path, judgment: JudgmentRun) -> Path:
    base, number = judgment.judgment_id, 1
    while True:
        folder = root / judgment.run_id / judgment.judgment_id
        try:
            folder.mkdir(parents=True)
            break
        except FileExistsError:
            number += 1
            judgment.judgment_id = f"{base}-{number}"
    text = judgment.model_dump_json(indent=2) + "\n"
    (folder / FILE_NAME).write_text(text, encoding="utf-8", newline="\n")
    return folder


def find_judgment(root: Path, run_id: str, judgment_id: str = "latest") -> Path | None:
    name = "*" if judgment_id == "latest" else judgment_id
    return max((p.parent for p in (root / run_id).glob(f"{name}/{FILE_NAME}")), default=None)
