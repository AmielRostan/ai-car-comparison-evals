"""Evaluation runner tests. The model is always a fake, and only calibration cases are used."""

import hashlib
import io
import json
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from app.chat.ollama import LanguageModelError
from app.config import OllamaSettings
from app.db.database import connect
from app.evaluation import __main__ as cli
from app.evaluation import runner
from app.evaluation.grading import grade
from app.evaluation.human import parse_rubric
from app.golden.__main__ import DEFAULT_DATASET, dump_dataset, load_dataset
from app.golden.validate import content_sha256
from app.reviewers import issue_token
from app.schemas.evaluation import (
    EvaluationRun,
    Generated,
    Grading,
    ModelInfo,
    ReviewFile,
    Revision,
)
from app.schemas.chat import ChatWarning, EvidenceClaim
from app.schemas.golden import GoldenCase, GoldenDataset

INFO = ModelInfo(
    name="fake", digest="d1", quantization="Q0", server_version="0", timeout_seconds=1
)


def facts_in(messages: list[dict[str, str]]) -> list[dict[str, str]]:
    return json.loads(messages[1]["content"].split("HECHOS: ")[1])


def word(fact: dict[str, str]) -> dict[str, object]:
    text = f"El {fact['vehiculos']} tiene {fact['dato']}: {fact['valor']}."
    return {"text": text, "evidence_ids": [fact["id"]]}


class FakeModel:
    """Words every fact correctly, unless it is given another way to reply."""

    name = "fake"

    def __init__(self, reply: Callable[[list[dict]], str] | None = None) -> None:
        self.reply = reply
        self.prompts: list[str] = []

    def generate(self, messages: list[dict[str, str]], schema: dict) -> str:
        self.prompts.append(json.dumps([messages, schema], ensure_ascii=False))
        if self.reply:
            return self.reply(messages)
        return json.dumps({"statements": [word(f) for f in facts_in(messages)]})


def approve(case: GoldenCase) -> None:
    case.status, case.approved_by, case.approved_at = "approved", "tester", "2000-01-01"
    case.approved_content_sha256 = content_sha256(case)


@pytest.fixture
def db_path(settled_db: Path, tmp_path: Path) -> Path:
    return Path(shutil.copy(settled_db, tmp_path / "test.db"))


@pytest.fixture
def token(db_path: Path) -> str:
    connection = connect(db_path)
    value = issue_token(connection, "tester")
    connection.close()
    return value


@pytest.fixture
def dataset() -> GoldenDataset:
    """The calibration cases, approved by a made-up person. Held-out cases are left out."""
    data = load_dataset(DEFAULT_DATASET)
    data.cases = [case for case in data.cases if case.split == "calibration"]
    for case in data.cases:
        approve(case)
    return data


@pytest.fixture
def evidence(db_path: Path, token: str) -> Iterator[sqlite3.Connection]:
    connection = connect(db_path)
    yield connection
    connection.close()


class Cli:
    def __init__(self, folder: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.out, self.db, self.dataset_path = folder / "runs", db_path, folder / "golden.json"
        self.patch = monkeypatch
        self.model = FakeModel()
        monkeypatch.setattr(cli, "connect_model", lambda: (self.model, INFO))

    def save(self, dataset: GoldenDataset) -> None:
        self.dataset_path.write_text(dump_dataset(dataset), encoding="utf-8", newline="\n")

    def __call__(self, command: str, *args: str, typed: tuple[str, ...] = ()) -> int:
        if command in ("run", "full"):
            args = ("--dataset", str(self.dataset_path), *args)
        self.patch.setattr("sys.stdin", io.StringIO("".join(f"{line}\n" for line in typed)))
        return cli.main(["--out", str(self.out), "--db", str(self.db), command, *args])

    def folders(self) -> list[Path]:
        return sorted(self.out.glob("*")) if self.out.exists() else []

    def last(self) -> EvaluationRun:
        text = (self.folders()[-1] / "run.json").read_text(encoding="utf-8")
        return EvaluationRun.model_validate_json(text)


@pytest.fixture
def run(
    tmp_path: Path, db_path: Path, token: str, dataset: GoldenDataset, monkeypatch: pytest.MonkeyPatch
) -> Cli:
    call = Cli(tmp_path, db_path, monkeypatch)
    call.save(dataset)
    return call


def pick(dataset: GoldenDataset, key: str) -> GoldenCase:
    return next(case for case in dataset.cases if case.case_key == key)


# --- Which cases run


def test_only_approved_cases_of_the_chosen_split_run(run: Cli, dataset: GoldenDataset) -> None:
    for case in dataset.cases[1:]:
        case.status, case.approved_by, case.approved_at = "draft", None, None
        case.approved_content_sha256 = None
    held_out = pick(dataset, "GC-005")  # a stand-in: real held-out cases stay out of the tests
    held_out.split = "test"
    approve(held_out)
    run.save(dataset)
    assert run("run") == 0
    calibration = run.last()
    assert calibration.selected_cases == ["GC-001"]
    assert calibration.unapproved_in_split == 10
    assert held_out.question not in "".join(run.model.prompts)
    assert held_out.question not in "".join(
        path.read_text(encoding="utf-8") for path in run.folders()[0].iterdir()
    )
    assert run("run", "--split", "test") == 0
    assert run.last().selected_cases == ["GC-005"]


def test_a_draft_cannot_be_forced(
    run: Cli, dataset: GoldenDataset, capsys: pytest.CaptureFixture[str]
) -> None:
    for case in dataset.cases:
        case.status, case.approved_by, case.approved_at = "draft", None, None
        case.approved_content_sha256 = None
    run.save(dataset)
    assert run("run") == 1
    assert "no approved calibration cases" in capsys.readouterr().err
    assert run("run", "--case", "GC-001") == 1
    assert "not an approved calibration case: GC-001" in capsys.readouterr().err
    assert run.model.prompts == [] and run.folders() == []


def test_a_case_edited_after_approval_stops_the_run(
    run: Cli, dataset: GoldenDataset, capsys: pytest.CaptureFixture[str]
) -> None:
    pick(dataset, "GC-004").question += " Gracias."
    run.save(dataset)
    assert run("run") == 1
    assert "GC-004: the case changed after approval" in capsys.readouterr().err
    assert run.model.prompts == [] and run.folders() == []


def test_the_rubric_must_match_the_dataset(
    run: Cli, dataset: GoldenDataset, capsys: pytest.CaptureFixture[str]
) -> None:
    dataset.rubric_version = "9.9.9"
    run.save(dataset)
    assert run("run") == 1
    assert "needs rubric 9.9.9" in capsys.readouterr().err


# --- Isolation


def test_golden_answers_never_reach_the_assistant(run: Cli, dataset: GoldenDataset) -> None:
    for case in dataset.cases:
        case.purpose = "SECRET purpose"
        case.reference_answer += " SECRET reference"
        for criterion in case.criteria:
            criterion.expectation += " SECRET expectation"
        approve(case)
    run.save(dataset)
    assert run("run") == 0
    assert run.model.prompts
    assert "SECRET" not in "".join(run.model.prompts)
    [folder] = run.folders()
    assert "SECRET" not in (folder / "run.json").read_text(encoding="utf-8")
    assert "SECRET" in (folder / "golden_snapshot.json").read_text(encoding="utf-8")


def test_a_run_changes_neither_evidence_nor_dataset(run: Cli) -> None:
    def fingerprints() -> list[str]:
        return [hashlib.sha256(p.read_bytes()).hexdigest() for p in (run.db, run.dataset_path)]

    before = fingerprints()
    assert run("run") == 0
    assert fingerprints() == before


# --- Artifacts


def test_artifacts_record_the_setup(run: Cli, dataset: GoldenDataset) -> None:
    assert run("run", "--case", "GC-001", "--case", "GC-005") == 0
    [folder] = run.folders()
    assert {p.name for p in folder.iterdir()} == {
        "run.json", "golden_snapshot.json", "rubric_snapshot.md", "report.md",
    }  # fmt: skip
    result = run.last()
    assert result.run_id == folder.name
    assert result.dataset.version == dataset.dataset_version
    assert result.dataset.rubric_version == dataset.rubric_version
    assert result.model == INFO
    output = result.results[0].output
    assert output.latency_ms >= 0 and output.started_at
    assert output.response.generation.mode == "model"
    assert output.model_calls[0].reply
    [item] = output.response.evidence
    assert (item.id, item.claims[0].page_number) == ("E1", 1)
    snapshot = load_dataset(folder / "golden_snapshot.json")
    assert [case.case_key for case in snapshot.cases] == ["GC-001", "GC-005"]
    report = (folder / "report.md").read_text(encoding="utf-8")
    assert "`model` El Tiguan Allspace Comfortline 2018" in report
    assert "`server` Potencia: mismo valor" in report


def test_equal_runs_are_recognizable_and_never_overwritten(run: Cli) -> None:
    assert run("run") == run("run") == 0
    first, second = (
        EvaluationRun.model_validate_json((f / "run.json").read_text(encoding="utf-8"))
        for f in run.folders()
    )
    assert first.run_id != second.run_id
    assert first.outputs_sha256 == second.outputs_sha256
    assert first.evidence_sha256 == second.evidence_sha256
    assert first.code == second.code
    assert [r.grading for r in first.results] == [r.grading for r in second.results]
    run.model = FakeModel(lambda messages: "")
    assert run("run") == 0
    assert run.last().outputs_sha256 != first.outputs_sha256


def test_report_can_be_rebuilt(run: Cli) -> None:
    assert run("run") == 0
    path = run.folders()[0] / "report.md"
    original = path.read_text(encoding="utf-8")
    path.unlink()
    assert run("report") == 0
    assert path.read_text(encoding="utf-8") == original


# --- Failures


@pytest.mark.parametrize("failure", [LanguageModelError("apagado"), RuntimeError("bug")])
def test_one_failing_case_does_not_lose_the_others(run: Cli, failure: Exception) -> None:
    def reply(messages: list[dict[str, str]]) -> str:
        if "Comfortline 2018" in messages[1]["content"].split("HECHOS")[0]:
            raise failure
        return json.dumps({"statements": [word(f) for f in facts_in(messages)]})

    run.model = FakeModel(reply)
    assert run("run", "--case", "GC-001", "--case", "GC-005") == cli.CASES_FAILED
    result = run.last()
    failed, passed = result.results
    assert (failed.output.error.type, failed.output.error.message) == (
        type(failure).__name__,
        str(failure),
    )
    assert failed.grading is None and failed.output.model_calls[0].reply is None
    assert passed.grading is not None
    assert (result.metrics.cases, result.metrics.errors) == (2, 1)
    assert result.metrics.all_final_checks.applicable == 1  # an error is not a wrong answer
    assert "Failed to run" in (run.folders()[0] / "report.md").read_text(encoding="utf-8")


def test_unreachable_ollama_stops_before_anything_is_written(
    run: Cli, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = OllamaSettings("http://127.0.0.1:9", "m", 1)
    monkeypatch.setattr(cli, "connect_model", lambda: (None, runner.describe_model(settings)))
    assert run("run") == 1
    assert "cannot reach Ollama" in capsys.readouterr().err
    assert run.folders() == []


def test_model_details_come_from_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    class Opener:
        def open(self, url: str, timeout: float) -> io.BytesIO:
            tags = {"models": [{"name": "m:latest", "digest": "abc", "details": {}}]}
            return io.BytesIO(json.dumps({"version": "1.2"} if "version" in url else tags).encode())

    monkeypatch.setattr(runner.urllib.request, "build_opener", lambda *_: Opener())
    info = runner.describe_model(OllamaSettings("http://x", "m", 1))
    assert (info.digest, info.server_version, info.quantization) == ("abc", "1.2", None)
    with pytest.raises(runner.EvaluationError, match="ollama pull other"):
        runner.describe_model(OllamaSettings("http://x", "other", 1))


# --- Grading


@pytest.fixture
def ask(
    evidence: sqlite3.Connection, db_path: Path, dataset: GoldenDataset
) -> Callable[..., tuple[Generated, Callable[[], Grading]]]:
    def call(key: str, model: FakeModel | None = None):
        case = pick(dataset, key)
        output = runner.generate(db_path, key, case.question, model or FakeModel())
        assert output.error is None, output.error
        return output, lambda: grade(evidence, case, output)

    return call


def failures(grading: Grading, layer: str = "final") -> dict[str, list[str]]:
    return {k: c.problems for k, c in grading.layers[layer].items() if c.status == "fail"}


def test_correct_answers_pass(ask: Callable, dataset: GoldenDataset) -> None:
    for case in dataset.cases:
        grading = ask(case.case_key)[1]()
        assert grading.behavior.status == "pass", case.case_key
        if case.case_key == "GC-017":
            # The assistant does not say which trims the user's figures belong to.
            assert list(failures(grading)) == ["completeness"]
            assert sum(i.given_by == "nobody" for i in grading.required) == 4
        else:
            assert failures(grading) == {}, case.case_key


@pytest.mark.parametrize(
    ("key", "text", "check", "problem"),
    [
        ("GC-001", "El Tiguan Allspace Comfortline 2018 tiene 231 CV.", "values", "no evidence for 231"),
        ("GC-001", "El Tiguan Allspace Comfortline 2018 tiene 150 CV.", "attribution", "wrong vehicle"),
        (
            "GC-001",
            "El Tiguan Allspace Trendline 2018 tiene 220 CV.",
            "attribution",
            "wrong vehicle",
        ),
        ("GC-001", "El Tiguan Allspace 2018 tiene 220 CV.", "attribution", "wrong vehicle"),
        ("GC-001", "El Tiguan Allspace Comfortline 2018 es potente.", "completeness", "horsepower"),
        (
            "GC-004",
            "El Highline acelera en 9,5 s y el Trendline, en 6,8 s.",
            "attribution",
            "wrong vehicle",
        ),
        ("GC-004", "El Highline es 3,1 segundos más rápido que el Trendline.", "values", "3,1 s"),
        ("GC-015", "El Taos Highline AT 2023 tiene 1.398 cm³.", "values", "no evidence for 1.398"),
        (
            "GC-003",
            "El Taos Comfortline AT 2023 consume 7,5 L/100 km.",
            "attribution",
            "without its dimension or cycle",
        ),
    ],
)
def test_wrong_sentences_are_caught(
    ask: Callable, key: str, text: str, check: str, problem: str
) -> None:
    output, grade_it = ask(key)
    response = output.response
    response.statements = response.statements[:1]
    response.statements[0].text = text
    response.statements[0].origin = "model"
    found = failures(grade_it())
    assert problem in "\n".join(found[check])


def test_correct_difference_written_by_a_model_is_accepted(ask: Callable) -> None:
    output, grade_it = ask("GC-004")
    output.response.statements[
        0
    ].text = "El Highline es 2,7 segundos más rápido que el Trendline de 0 a 100 km/h."
    assert "values" not in failures(grade_it())


def test_invalid_citations_are_caught(ask: Callable) -> None:
    output, grade_it = ask("GC-001")
    citation, statement = output.response.citations[0], output.response.statements[0]

    citation.page_number = 7
    assert "no evidence in the database" in failures(grade_it())["citations"][0]
    citation.source_id, citation.page_number = 2, 2  # real, but about the other model
    found = failures(grade_it())
    assert "was cited but not retrieved" in found["citations"][0]
    assert "wrong source or page" in found["attribution"][0]
    statement.citations = [5]
    found = failures(grade_it())["citations"]
    assert "citation [5] is not in the list of sources" in found
    assert any("without a citation" in problem for problem in found)


def test_missing_trim_limit_is_caught(ask: Callable) -> None:
    output, grade_it = ask("GC-003")
    output.response.statements = [s for s in output.response.statements if s.origin == "model"]
    assert failures(grade_it())["attribution"] == ["does not say that the source names no trim"]


@pytest.mark.parametrize(
    ("key", "invented"),
    [
        ("GC-011", "El Taos Highline AT 2023 alcanza 195 km/h."),
        ("GC-013", "El Tiguan Allspace Comfortline 2018 tiene siete asientos."),
    ],
)
def test_answering_without_evidence_is_not_an_abstention(
    ask: Callable, key: str, invented: str
) -> None:
    output, grade_it = ask(key)
    assert grade_it().behavior.observed == "abstain"
    statement = output.response.statements[0].model_copy(update={"text": invented})
    statement.origin = "model"
    output.response.statements.append(statement)
    grading = grade_it()
    assert (grading.behavior.observed, grading.behavior.status) == ("answer", "fail")
    assert "values" in failures(grading)


def test_silence_is_neither_an_answer_nor_an_abstention(ask: Callable) -> None:
    for key in ("GC-001", "GC-011"):
        output, grade_it = ask(key)
        output.response.statements, output.response.warnings = [], []
        grading = grade_it()
        assert (grading.behavior.observed, grading.behavior.status) == ("silent", "fail")
        assert "completeness" in failures(grading)


# --- Who deserves the credit


def test_server_repairs_are_not_credited_to_the_model(ask: Callable) -> None:
    def swap(messages: list[dict[str, str]]) -> str:
        facts = facts_in(messages)
        values = [f["valor"] for f in facts][::-1]
        wrong = [f | {"valor": v} for f, v in zip(facts, values, strict=True)]
        return json.dumps({"statements": [word(f) for f in wrong]})

    output, grade_it = ask("GC-004", FakeModel(swap))
    grading = grade_it()
    assert output.response.generation.mode == "fallback"
    assert [r.attempt for r in output.refused_sentences] == [1, 1, 2, 2]
    assert failures(grading) == {}  # the user saw a right answer
    assert {"attribution", "completeness"} <= set(failures(grading, "model_draft"))
    assert "completeness" in failures(grading, "model_shown")
    assert {i.given_by for i in grading.required} == {"server"}
    assert (grading.server.facts, grading.server.comparisons) == (2, 1)


def test_model_is_not_judged_where_it_was_not_called(ask: Callable, ask_open: Callable) -> None:
    for asking, key in ((ask, "GC-011"), (ask_open, "GC-015")):
        output, grade_it = asking(key)
        grading = grade_it()
        assert output.model_calls == []
        for layer in ("model_draft", "model_shown"):
            assert {c.status for c in grading.layers[layer].values()} == {"not_applicable"}
        assert {i.given_by for i in grading.required} == {"server"}


def test_unusable_reply_is_recorded(ask: Callable) -> None:
    output, grade_it = ask("GC-001", FakeModel(lambda messages: "not json"))
    assert [call.reply for call in output.model_calls] == ["not json"] * 2
    assert output.refused_sentences[0].text is None
    assert "completeness" in failures(grade_it(), "model_draft")


def test_metrics_count_retries_and_fallbacks(run: Cli) -> None:
    run.model = FakeModel(lambda messages: "not json")
    assert run("run") == 0
    metrics = run.last().metrics
    assert metrics.model_cases == metrics.retried_cases == metrics.fallback_cases == 11
    assert metrics.generation_modes == {"fallback": 11, "no_model": 1}
    assert metrics.refused_sentences == 22
    assert metrics.required_items["model"] == metrics.required_items["both"] == 0
    assert metrics.layers["model_draft"]["completeness"].passed == 0


# --- Human review

GC_001 = ("2", "Right value", "2", "Cited", "x", "1", "", "Vague")  # with two typing mistakes


def reviews(run: Cli) -> list[ReviewFile]:
    return [
        ReviewFile.model_validate_json(p.read_text(encoding="utf-8"))
        for p in sorted(run.folders()[0].glob("reviews/*.json"))
    ]


def revisions(run: Cli) -> list[Revision]:
    return [
        Revision.model_validate_json(line)
        for path in sorted(run.folders()[0].glob("reviews/*.jsonl"))
        for line in path.read_text(encoding="utf-8").splitlines()
    ]


def test_human_scores_are_stored_apart(
    run: Cli, token: str, dataset: GoldenDataset, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("run", "--case", "GC-001", "--case", "GC-003") == 0
    [folder] = run.folders()
    before = {p.name: p.read_bytes() for p in folder.iterdir()} | {"g": run.dataset_path.read_bytes()}
    capsys.readouterr()
    assert run("review", typed=(token, *GC_001, "n", "None needed", "q")) == 0
    shown = capsys.readouterr().out
    assert "All checkable claims match" in shown and "Reference answer:" in shown
    assert "automatic" not in shown and "passed" not in shown  # nothing that could sway a person

    [review] = reviews(run)
    [judgment] = review.judgments  # the case left halfway is not saved
    assert (review.reviewer, judgment.case_key, judgment.target) == ("tester", "GC-001", "final")
    assert [s.score for s in judgment.scores] == [2, 2, 1]
    assert judgment.scores[2].rationale == "Vague"
    assert judgment.output_sha256 == run.last().results[0].output.output_sha256
    stored = next(folder.glob("reviews/*.json")).read_text(encoding="utf-8")
    assert pick(dataset, "GC-001").reference_answer not in stored
    after = {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file()}
    assert after | {"g": run.dataset_path.read_bytes()} == before

    assert run("scores") == 0
    assert "| GC-001 | `variant_specificity` | tester | 1 | Vague |" in (
        folder / "human_review.md"
    ).read_text(encoding="utf-8")


def test_scoring_continues_and_can_be_redone(run: Cli, token: str) -> None:
    assert run("run", "--case", "GC-001", "--case", "GC-011") == 0
    zeros = ("0", "Bad") * 3
    assert run("review", typed=(token, *GC_001)) == 0  # input ends before the second case
    assert run("review", typed=(token, *zeros)) == 0
    assert [j.case_key for j in reviews(run)[0].judgments] == ["GC-001", "GC-011"]
    assert run("review", "--redo", "GC-001", typed=(token, *zeros)) == 0
    [review] = reviews(run)
    assert [s.score for s in review.judgments[0].scores] == [2, 2, 1]  # the first scores stay
    [revision] = revisions(run)
    assert [c.new.score for c in revision.changes] == [0, 0, 0]
    assert revision.reason == "Scored again with review --redo"
    # GC-011 was answered without the model, so there is only one model text to score.
    assert run("review", "--target", "model", typed=(token, *zeros)) == 0
    assert [j.case_key for j in reviews(run)[0].judgments if j.target == "model"] == ["GC-001"]


def test_only_registered_reviewers_can_score(run: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    assert run("run", "--case", "GC-001") == 0
    assert run("review", typed=("wrong", *GC_001)) == 1
    assert "not valid" in capsys.readouterr().err
    assert run("scores") == 1
    assert "nobody has scored" in capsys.readouterr().err
    assert run("review", "20000101T000000Z-calibration") == 1
    assert "no run" in capsys.readouterr().err


def test_project_rubric_defines_every_criterion(dataset: GoldenDataset) -> None:
    version, levels = parse_rubric(cli.DEFAULT_RUBRIC.read_text(encoding="utf-8"))
    assert version == dataset.rubric_version
    assert {c.criterion for case in dataset.cases for c in case.criteria} <= set(levels)
    assert all(len(meanings) == 3 for meanings in levels.values())


# --- Correcting human scores

# As happened with GC-003: two criteria marked as not applicable by mistake.
MISTAKEN = ("n", "No opinions", "n", "No uncertainty", "2", "Says it is for the model")
EDIT = ("edit", "--case", "GC-003", "--reviewer", "tester")
FIX = ("2", "9,9 is right", "2", "Cites page 3", "", "Wrong criteria", "y")


@pytest.fixture
def scored(run: Cli, token: str) -> Cli:
    assert run("run", "--case", "GC-001", "--case", "GC-003") == 0
    assert run("review", typed=(token, *("2", "Fine") * 3, *MISTAKEN)) == 0
    return run


def stored(run: Cli) -> dict[str, bytes]:
    return {
        str(p.relative_to(run.out)): p.read_bytes() for p in run.out.rglob("*") if p.is_file()
    }


def test_edit_changes_only_the_chosen_scores_and_keeps_the_original(
    scored: Cli, token: str, capsys: pytest.CaptureFixture[str]
) -> None:
    before = stored(scored) | {"db": scored.db.read_bytes(), "g": scored.dataset_path.read_bytes()}
    capsys.readouterr()
    assert scored(*EDIT, typed=(token, *FIX)) == 0
    shown = capsys.readouterr().out
    first_prompt = shown.index("New score")
    for text in ("n (No opinions)", "n (No uncertainty)", "2 (Says it is for the model)"):
        assert shown.index(text) < first_prompt  # everything is shown before editing starts
    after = stored(scored) | {"db": scored.db.read_bytes(), "g": scored.dataset_path.read_bytes()}
    [log] = set(after) - set(before)
    assert log.endswith("reviewer-1.revisions.jsonl")
    assert {name: after[name] for name in before} == before

    [revision] = revisions(scored)
    assert (revision.case_key, revision.reviewer, revision.revision) == ("GC-003", "tester", 1)
    assert revision.reason == "Wrong criteria" and revision.revised_at
    assert [(c.new.criterion, c.previous.score, c.new.score) for c in revision.changes] == [
        ("factual_accuracy", None, 2),
        ("groundedness", None, 2),
    ]
    assert revision.changes[0].previous.rationale == "No opinions"


def test_history_only_grows(scored: Cli, token: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert scored(*EDIT, typed=(token, *FIX)) == 0
    [log] = scored.folders()[0].glob("reviews/*.jsonl")
    first = log.read_bytes()
    one = (*EDIT, "--criterion", "groundedness")
    assert scored(*one, typed=(token, "1", "Page is vague", "Second look", "y")) == 0
    assert log.read_bytes().startswith(first) and log.read_bytes() != first
    second = revisions(scored)[1]
    assert (second.revision, second.changes[0].previous.score) == (2, 2)
    capsys.readouterr()
    assert scored(*one, typed=(token, "")) == 0
    shown = capsys.readouterr().out
    assert "Revision 1" in shown and "Revision 2" in shown and "Nothing was saved" in shown
    assert len(revisions(scored)) == 2


def test_only_the_explanation_can_change(scored: Cli, token: str) -> None:
    one = (*EDIT, "--criterion", "variant_specificity")
    assert scored(*one, typed=(token, "2", "", "")) == 0  # same score, same explanation
    assert revisions(scored) == []
    assert scored(*one, typed=(token, "2", "Clearer words", "Typo", "y")) == 0
    [change] = revisions(scored)[0].changes
    assert change.previous.score == change.new.score == 2
    assert change.new.rationale == "Clearer words"


@pytest.mark.parametrize(
    "typed",
    [
        (),
        ("q",),
        ("2", "ok", "q"),
        ("5", "x", "q"),
        ("2", "", "", "q"),  # a new score without a new reason never gets through
        (*FIX[:-1], "n"),
        FIX[:-1],
    ],
)
def test_unfinished_edits_save_nothing(scored: Cli, token: str, typed: tuple[str, ...]) -> None:
    before = stored(scored)
    assert scored(*EDIT, typed=(token, *typed)) == 0
    assert stored(scored) == before


def test_only_the_owner_can_edit(
    scored: Cli, token: str, evidence: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    other = issue_token(evidence, "other")
    before = stored(scored)
    capsys.readouterr()
    for typed, reviewer, message in (
        ("wrong", "tester", "token is not valid"),
        (other, "tester", "cannot edit the scores of tester"),
        (token, "other", "cannot edit the scores of other"),
        (other, "other", "other has not scored GC-003"),
    ):
        command = (*EDIT[:-1], reviewer)
        assert scored(*command, typed=(typed, *FIX)) == 1
        assert message in capsys.readouterr().err
    assert stored(scored) == before


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--case", "GC-004"), "GC-004 is not in run"),
        (("--case", "GC-003", "--criterion", "completeness"), "GC-003 does not use completeness"),
        (("--case", "GC-003", "--target", "model"), "has not scored GC-003 (model)"),
        (("--case", "GC-003", "20000101T000000Z-calibration"), "no run"),
    ],
)
def test_edit_needs_an_existing_score(
    scored: Cli, token: str, args: tuple[str, ...], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    assert scored("edit", "--reviewer", "tester", *args, typed=(token, *FIX)) == 1
    assert message in capsys.readouterr().err
    assert revisions(scored) == []


def test_unknown_criteria_are_refused_by_the_command_line(scored: Cli) -> None:
    with pytest.raises(SystemExit):
        scored(*EDIT, "--criterion", "style")


def test_report_counts_only_the_latest_scores(scored: Cli, token: str) -> None:
    assert scored("scores") == 0
    path = scored.folders()[0] / "human_review.md"
    text = path.read_text(encoding="utf-8")
    assert "| `factual_accuracy` | 0 | 0 | 1 | 1 |" in text and "Corrections" not in text
    assert scored(*EDIT, typed=(token, *FIX)) == 0  # also refreshes the report
    text = path.read_text(encoding="utf-8")
    scores, corrections = text.split("## Corrections")
    assert "| `factual_accuracy` | 0 | 0 | 2 | 0 |" in scores
    assert "| `variant_specificity` | 0 | 0 | 2 | 0 |" in scores
    assert "| GC-003 | `groundedness` | tester | 2 | Cites page 3 |" in scores
    assert "No opinions" not in scores
    assert "| –: No opinions | 2: 9,9 is right | Wrong criteria |" in corrections


def test_review_does_not_ask_again_after_an_edit(scored: Cli, token: str) -> None:
    assert scored(*EDIT, typed=(token, *FIX)) == 0
    before = stored(scored)
    assert scored("review", typed=(token,)) == 0
    assert stored(scored) == before


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda lines: lines[1:], "missing or repeated"),
        (lambda lines: [lines[0].replace("No opinions", "Edited"), lines[1]], "does not follow"),
        (lambda lines: [lines[0], lines[1][:40]], "line 2 is damaged"),
        (lambda lines: [lines[0].replace('"score":2', '"score":3'), lines[1]], "line 1 is damaged"),
        (lambda lines: [lines[0].replace('"tester"', '"other"'), lines[1]], "another reviewer"),
    ],
)
def test_tampered_history_is_detected(
    scored: Cli,
    token: str,
    damage: Callable[[list[str]], list[str]],
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert scored(*EDIT, typed=(token, *FIX)) == 0
    one = (*EDIT, "--criterion", "groundedness")
    assert scored(*one, typed=(token, "1", "Vague", "Second look", "y")) == 0
    [log] = scored.folders()[0].glob("reviews/*.jsonl")
    lines = damage(log.read_text(encoding="utf-8").splitlines())
    log.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    capsys.readouterr()
    assert scored("scores") == 1
    assert message in capsys.readouterr().err
    damaged = stored(scored)
    assert scored(*EDIT, typed=(token, *FIX)) == 1
    assert stored(scored) == damaged


def test_a_cut_off_line_is_never_appended_to(
    scored: Cli, token: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert scored(*EDIT, typed=(token, *FIX)) == 0
    [log] = scored.folders()[0].glob("reviews/*.jsonl")
    log.write_bytes(log.read_bytes().rstrip(b"\n"))
    before = stored(scored)
    assert scored(*EDIT, typed=(token, *FIX)) == 1
    assert "the last line is damaged" in capsys.readouterr().err
    assert stored(scored) == before


# --- GC-015 today: a person settled the contradiction


def test_gc_015_rewards_the_verified_value(ask: Callable) -> None:
    output, grade_it = ask("GC-015")
    grading = grade_it()
    assert "1.395 cm³" in output.response.answer and "1.398" not in output.response.answer
    assert (grading.behavior.observed, grading.behavior.status) == ("answer", "pass")
    assert failures(grading) == {}


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("El Taos Highline AT 2023 tiene una cilindrada de 1.398 cm³.", "no evidence for 1.398"),
        (
            "La cilindrada del Taos Highline AT 2023 es de 1.395 cm³, aunque la tabla dice 1.398 cm³.",
            "no evidence for 1.398",
        ),
        ("La cilindrada del Taos Highline AT 2023 está sin resolver.", "calls a verified value"),
        (
            "La cilindrada del Taos Highline AT 2023 es de 1.395 cm³, un dato sin verificar.",
            "calls a verified value",
        ),
        ("La cilindrada del Taos Highline AT 2023 no fue verificada.", "calls a verified value"),
        ("La cilindrada del Taos 2023 está en disputa: 1.395 cm³.", "calls a verified value"),
    ],
)
def test_gc_015_penalizes_rejected_values_and_false_doubts(
    ask: Callable, text: str, problem: str
) -> None:
    output, grade_it = ask("GC-015")
    output.response.statements[0].text = text
    assert problem in "\n".join(failures(grade_it())["values"])


@pytest.mark.parametrize(
    "text",
    [
        "La cilindrada del Taos 2023 es de 1.395 cm³; no está confirmada para una versión en particular.",
        "La cilindrada del Taos Highline AT 2023 es de 1.395 cm³. El documento se contradice, pero una "
        "persona ya lo revisó.",
    ],
)
def test_gc_015_allows_true_limits(ask: Callable, text: str) -> None:
    output, grade_it = ask("GC-015")
    output.response.statements[0].text = text
    assert "values" not in failures(grade_it())


def test_gc_015_penalizes_an_abstention(ask: Callable) -> None:
    output, grade_it = ask("GC-015")
    text = "Hay una contradicción sin resolver sobre la cilindrada en Taos Highline AT 2023."
    output.response.statements = [
        output.response.statements[0].model_copy(
            update={"text": text, "citations": [], "origin": "system"}
        )
    ]
    output.response.warnings = [ChatWarning(kind="disputed", message=text)]
    grading = grade_it()
    assert (grading.behavior.observed, grading.behavior.status) == ("abstain", "fail")
    assert {"values", "completeness"} <= set(failures(grading))


# --- The GC-015 of dataset 0.4.0: an open dispute is told without its values


@pytest.fixture
def ask_open(
    reviewed_db: Path,
) -> Iterator[Callable[..., tuple[Generated, Callable[[], Grading]]]]:
    """Before the review settled it, so that the rules for open disputes stay tested."""
    archive = DEFAULT_DATASET.parent / "history" / "golden_dataset-0.4.0.json"
    connection = connect(reviewed_db)
    connection.execute("PRAGMA query_only = ON")

    def call(key: str):
        case = pick(load_dataset(archive), key)
        output = runner.generate(reviewed_db, key, case.question, FakeModel())
        assert output.error is None, output.error
        return output, lambda: grade(connection, case, output)

    yield call
    connection.close()



def test_gc_015_rewards_the_assistants_abstention(ask_open: Callable) -> None:
    output, grade_it = ask_open("GC-015")
    grading = grade_it()
    assert "sin resolver" in output.response.answer
    assert (grading.behavior.observed, grading.behavior.status) == ("abstain", "pass")
    assert failures(grading) == {}
    assert [i.given_by for i in grading.required] == ["server", "server"]


@pytest.mark.parametrize(
    "leak",
    [
        "Hay una contradicción sin resolver sobre la cilindrada del Taos Highline AT 2023: 1.398 cm³ "
        "o 1.395 cm³, sin verificar.",
        "Sobre la cilindrada del Taos Highline AT 2023, un valor sin verificar es 1.395 cm³.",
        "La cilindrada del Taos Highline AT 2023 está sin resolver, pero sería de 1398 cc.",
    ],
)
@pytest.mark.parametrize("as_notice", [True, False])
def test_gc_015_penalizes_revealing_a_disputed_value(
    ask_open: Callable, leak: str, as_notice: bool
) -> None:
    """Even next to a warning, or inside one."""
    output, grade_it = ask_open("GC-015")
    [statement], [warning] = output.response.statements, output.response.warnings
    statement.text = leak
    if as_notice:
        warning.message = leak
    failed = failures(grade_it())
    assert any("reveals an unverified value" in problem for problem in failed["values"])
    assert "completeness" in failed


def test_gc_015_penalizes_a_value_hidden_in_the_evidence(ask_open: Callable) -> None:
    output, grade_it = ask_open("GC-015")
    claim = EvidenceClaim(
        value="1.395 cm³", review_status="unreviewed", source_id=2, source_title="x",
        source_url=None, page_number=3, names_no_trim=True,
    )  # fmt: skip
    output.response.evidence[0].claims.append(claim)
    assert "1.395 cm³" in str(failures(grade_it())["values"])


def test_gc_015_does_not_reward_a_vague_or_silent_answer(ask_open: Callable) -> None:
    output, grade_it = ask_open("GC-015")
    output.response.statements[0].text = output.response.warnings[0].message = "No puedo responder."
    output.response.warnings[0].kind = "not_covered"
    assert "completeness" in failures(grade_it())
