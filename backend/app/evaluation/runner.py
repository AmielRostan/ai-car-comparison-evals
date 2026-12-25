"""Runs approved golden cases through the assistant exactly as a user would."""

import hashlib
import json
import re
import sqlite3
import subprocess
import tempfile
import time
import urllib.request
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import get_args

from app.chat.ollama import LanguageModel, Message
from app.chat.service import answer_question
from app.config import REPO_ROOT, OllamaSettings
from app.evaluation.grading import grade
from app.golden.validate import validate_case
from app.observability.store import TraceStore
from app.observability.tracing import start_trace
from app.schemas.chat import ChatResponse
from app.schemas.evaluation import (
    CaseError,
    CaseResult,
    CheckResult,
    CodeInfo,
    DatasetInfo,
    EvaluationRun,
    Generated,
    Latency,
    Layer,
    LayerCheck,
    Metrics,
    ModelCall,
    ModelInfo,
    Provider,
    Rate,
    RefusedSentence,
    ServerContribution,
)
from app.schemas.golden import GoldenCase, GoldenDataset

APP = Path(__file__).resolve().parents[1]
# Everything that shapes an answer, including the prompt and the model options.
ASSISTANT_FILES = (
    *sorted((APP / "chat").glob("*.py")),
    APP / "schemas" / "chat.py",
    APP / "wording.py",
    APP / "ingestion" / "documents.py",
    APP / "ingestion" / "normalize.py",
)
# Only what decides the automatic results, so that work on human scoring leaves it alone.
EVALUATOR_FILES = (APP / "evaluation" / "grading.py", APP / "evaluation" / "runner.py")
EVIDENCE_TABLES = ("vehicle_model", "vehicle_variant", "evidence_source", "technical_specification")


class EvaluationError(Exception):
    """The run cannot start. Nothing was written."""


def sha256(value: object) -> str:
    text = value if isinstance(value, str) else json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


# --- What is being evaluated


def _files_sha256(files: Iterable[Path]) -> str:
    # read_text turns CRLF into LF, so a Git checkout does not change the result.
    return sha256([[f.name, f.read_text(encoding="utf-8")] for f in files])


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(
            ["git", "-C", str(REPO_ROOT), *args], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def describe_code() -> CodeInfo:
    changes = _git("status", "--porcelain")
    return CodeInfo(
        assistant_sha256=_files_sha256(ASSISTANT_FILES),
        evaluator_sha256=_files_sha256(EVALUATOR_FILES),
        git_commit=_git("rev-parse", "HEAD"),
        uncommitted_changes=None if changes is None else bool(changes),
    )


def describe_model(settings: OllamaSettings) -> ModelInfo:
    """Ask Ollama which exact model it has. Fails early if it could not answer at all."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(path: str) -> dict:
        with opener.open(f"{settings.base_url}{path}", timeout=10) as response:
            return json.load(response)

    try:
        version = get("/api/version").get("version")
        models = {m["name"]: m for m in get("/api/tags")["models"]}
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise EvaluationError(
            f"cannot reach Ollama at {settings.base_url}. Start it with: ollama serve"
        ) from error
    found = models.get(settings.model) or models.get(f"{settings.model}:latest")
    if found is None:
        raise EvaluationError(
            f"Ollama does not have {settings.model}. Get it with: ollama pull {settings.model}"
        )
    return ModelInfo(
        name=settings.model,
        digest=found.get("digest"),
        quantization=(found.get("details") or {}).get("quantization_level"),
        server_version=version,
        timeout_seconds=settings.timeout_seconds,
    )


def evidence_sha256(connection: sqlite3.Connection) -> str:
    return sha256(
        {
            table: [list(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in EVIDENCE_TABLES
        }
    )


def select_cases(
    connection: sqlite3.Connection, dataset: GoldenDataset, split: str, only: list[str]
) -> list[GoldenCase]:
    """Approved cases of one split. An approval that no longer holds stops the run."""
    cases = [c for c in dataset.cases if c.split == split and c.status == "approved"]
    if only:
        approved = {c.case_key for c in cases}
        if refused := [key for key in dict.fromkeys(only) if key not in approved]:
            raise EvaluationError(f"not an approved {split} case: {', '.join(refused)}")
        cases = [c for c in cases if c.case_key in only]
    if not cases:
        raise EvaluationError(
            f"no approved {split} cases. Review one with: python -m app.golden report, "
            "then python -m app.golden approve CASE"
        )
    problems = [f"{c.case_key}: {p}" for c in cases for p in validate_case(connection, c)]
    if problems:
        raise EvaluationError("approved cases are no longer valid:\n  " + "\n  ".join(problems))
    return cases


# --- Generation. Nothing here may receive a GoldenCase.


class RecordingModel:
    """Passes calls through unchanged and keeps what the model really wrote."""

    def __init__(self, inner: LanguageModel) -> None:
        self.name = inner.name
        self._inner = inner
        self.calls: list[ModelCall] = []

    def generate(self, messages: list[Message], schema: dict) -> str:
        started = time.monotonic()
        reply = None
        try:
            reply = self._inner.generate(messages, schema)
            return reply
        finally:
            self.calls.append(
                ModelCall(
                    prompt_sha256=sha256([messages, schema]),
                    reply=reply,
                    duration_ms=round((time.monotonic() - started) * 1000),
                )
            )


def _refused(response: ChatResponse) -> list[RefusedSentence]:
    """Group the assistant's list of «sentence»: reason by sentence."""
    found: dict[tuple[int, str | None], list[str]] = {}
    for attempt, problems in enumerate(response.generation.rejected, start=1):
        for problem in problems:
            match = re.fullmatch(r"«(.*?)»: (.*)", problem, re.DOTALL)
            text, reason = match.groups() if match else (None, problem)
            found.setdefault((attempt, text), []).append(reason)
    return [RefusedSentence(attempt=a, text=t, reasons=r) for (a, t), r in found.items()]


def output_sha256(response: ChatResponse) -> str:
    return sha256(response.model_dump(mode="json", exclude={"generation": {"duration_ms"}}))


def generate(
    db_path: Path,
    case_key: str,
    question: str,
    llm: LanguageModel,
    traces: TraceStore | None = None,
    run_id: str | None = None,
) -> Generated:
    """Ask the assistant one question. It is given nothing else about the case."""
    recorder = RecordingModel(llm)
    started_at, started = _now(), time.monotonic()
    response = error = None
    try:
        with start_trace(
            "evaluation_case", "evaluation", traces, run_id=run_id, case_key=case_key
        ) as trace:
            response = answer_question(db_path, question, recorder)
            trace.response_sha256 = output_sha256(response)
            attempts = response.generation.attempts
            trace.root.set(mode=response.generation.mode, retries=max(0, attempts - 1))
    except Exception as failure:  # one broken case must not lose the others
        error = CaseError(type=type(failure).__name__, message=str(failure))
    return Generated(
        case_key=case_key,
        question=question,
        started_at=started_at,
        latency_ms=round((time.monotonic() - started) * 1000),
        model_calls=recorder.calls,
        refused_sentences=_refused(response) if response else [],
        response=response,
        error=error,
        output_sha256=output_sha256(response) if response else None,
        trace_id=trace.trace_id if trace.saved else None,
    )


# --- Metrics


def _rate(checks: Iterable[CheckResult]) -> Rate:
    statuses = Counter(check.status for check in checks)
    return Rate(passed=statuses["pass"], applicable=statuses["pass"] + statuses["fail"])


def measure(results: list[CaseResult]) -> Metrics:
    graded = [r.grading for r in results if r.grading]
    generations = [r.output.response.generation for r in results if r.output.response]
    times = [r.output.latency_ms for r in results if r.output.response]
    final_ok = [
        g.behavior.status != "fail" and all(c.status != "fail" for c in g.layers["final"].values())
        for g in graded
    ]
    providers = Counter(item.given_by for g in graded for item in g.required)
    return Metrics(
        cases=len(results),
        errors=len(results) - len(graded),
        behavior=_rate(CheckResult(status=g.behavior.status) for g in graded),
        layers={
            layer: {
                check: _rate(g.layers[layer][check] for g in graded)
                for check in get_args(LayerCheck)
            }
            for layer in get_args(Layer)
        },
        all_final_checks=Rate(passed=sum(final_ok), applicable=len(final_ok)),
        required_items={provider: providers[provider] for provider in get_args(Provider)},
        generation_modes=dict(sorted(Counter(g.mode for g in generations).items())),
        model_cases=sum(bool(r.output.model_calls) for r in results),
        retried_cases=sum(len(r.output.model_calls) > 1 for r in results),
        refused_sentences=sum(len(r.output.refused_sentences) for r in results),
        fallback_cases=sum(g.mode == "fallback" for g in generations),
        server=ServerContribution(
            facts=sum(g.server.facts for g in graded),
            comparisons=sum(g.server.comparisons for g in graded),
            notices=sum(g.server.notices for g in graded),
        ),
        latency=Latency(first_ms=times[0], median_ms=round(median(times)), max_ms=max(times))
        if times
        else None,
    )


# --- The whole run


def run_cases(
    connection: sqlite3.Connection,
    dataset: GoldenDataset,
    dataset_info: DatasetInfo,
    split: str,
    cases: list[GoldenCase],
    llm: LanguageModel,
    model: ModelInfo,
    progress: Callable[[str], None] = lambda line: None,
    traces: TraceStore | None = None,
) -> EvaluationRun:
    started = datetime.now(UTC)
    run_id = f"{started:%Y%m%dT%H%M%SZ}-{split}"
    with tempfile.TemporaryDirectory() as folder:
        # A private copy keeps the evidence fixed even if someone reviews claims meanwhile.
        frozen = Path(folder) / "evidence.db"
        with closing(sqlite3.connect(frozen)) as copy:
            connection.backup(copy)
        outputs = []
        for number, case in enumerate(cases, start=1):
            output = generate(frozen, case.case_key, case.question, llm, traces, run_id)
            outcome = output.error.message if output.error else output.response.generation.mode
            progress(
                f"[{number}/{len(cases)}] {case.case_key}  {output.latency_ms / 1000:.1f} s  {outcome}"
            )
            outputs.append(output)
        # Grading starts only after every answer exists.
        with closing(sqlite3.connect(frozen)) as copy:
            copy.row_factory = sqlite3.Row
            copy.execute("PRAGMA query_only = ON")
            fingerprint = evidence_sha256(copy)
            results = [
                CaseResult(
                    category=case.category,
                    approved_content_sha256=case.approved_content_sha256,
                    output=output,
                    grading=grade(copy, case, output) if output.response else None,
                )
                for case, output in zip(cases, outputs, strict=True)
            ]
    return EvaluationRun(
        run_id=run_id,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
        split=split,
        selected_cases=[c.case_key for c in cases],
        unapproved_in_split=sum(c.split == split and c.status == "draft" for c in dataset.cases),
        dataset=dataset_info,
        evidence_sha256=fingerprint,
        code=describe_code(),
        model=model,
        outputs_sha256=sha256([[o.case_key, o.output_sha256] for o in outputs]),
        metrics=measure(results),
        results=results,
    )
