"""Golden dataset checks, run on a throwaway database with simulated human reviews."""

import io
import shutil
import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from app import reviewers
from app.db.database import connect
from app.golden import __main__ as cli
from app.golden.validate import content_sha256, validate_case, validate_dataset
from app.schemas.golden import Difference, GoldenCase, GoldenDataset


@pytest.fixture
def db_path(settled_db: Path, tmp_path: Path) -> Path:
    return Path(shutil.copy(settled_db, tmp_path / "test.db"))


@pytest.fixture
def evidence(db_path: Path) -> Iterator[sqlite3.Connection]:
    connection = connect(db_path)
    yield connection
    connection.close()


@pytest.fixture
def dataset() -> GoldenDataset:
    """The project's cases as drafts, whatever has been approved since."""
    loaded = cli.load_dataset(cli.DEFAULT_DATASET)
    for case in loaded.cases:
        case.status = "draft"
        case.approved_by = case.approved_at = case.approved_content_sha256 = None
    return loaded


HISTORY = cli.DEFAULT_DATASET.parent / "history"


def draft(case: GoldenCase) -> GoldenCase:
    case.status = "draft"
    case.approved_by = case.approved_at = case.approved_content_sha256 = None
    return case


@pytest.fixture
def open_dispute(reviewed_db: Path) -> Iterator[tuple[sqlite3.Connection, GoldenCase]]:
    """The Taos before the review settled it, with the GC-015 of that moment."""
    connection = connect(reviewed_db)
    connection.execute("PRAGMA query_only = ON")
    yield connection, draft(pick(cli.load_dataset(HISTORY / "golden_dataset-0.4.0.json"), "GC-015"))
    connection.close()


def pick(dataset: GoldenDataset, key: str) -> GoldenCase:
    return next(case for case in dataset.cases if case.case_key == key)


def test_project_dataset_is_valid(evidence: sqlite3.Connection) -> None:
    """Uses the file as it is, including any approvals."""
    actual = cli.load_dataset(cli.DEFAULT_DATASET)
    for name in {case.approved_by for case in actual.cases if case.approved_by}:
        reviewers.issue_token(evidence, name)
    assert validate_dataset(evidence, actual) == []
    assert {case.language for case in actual.cases} == {"es"}


def test_categories_are_in_both_splits(dataset: GoldenDataset) -> None:
    """Except contradictions: only one is documented, so only one split can use it."""
    placed: dict[str, set[str]] = {}
    for case in dataset.cases:
        placed.setdefault(case.category, set()).add(case.split)
    assert placed.pop("contradictory_sources") == {"calibration"}
    assert len(placed) == 5
    assert all(splits == {"calibration", "test"} for splits in placed.values())


def test_pending_claims_are_never_facts(evidence: sqlite3.Connection, dataset: GoldenDataset) -> None:
    """With no human reviews, every case that relies on a fact must fail."""
    evidence.execute(
        "UPDATE technical_specification SET review_status = 'unreviewed',"
        " reviewed_by = NULL, reviewed_at = NULL"
    )
    failing = {key for key, problem in validate_dataset(evidence, dataset) if "not a fact" in problem}
    assert failing == {
        case.case_key for case in dataset.cases if any(r.role == "fact" for r in case.evidence)
    }


def claim_as_fact(case: GoldenCase) -> None:
    for reference in case.evidence:
        reference.role = "fact"


def change(field: str, value: object, index: int = 0) -> Callable[[GoldenCase], None]:
    return lambda case: setattr(case.evidence[index], field, value)


def reword(old: str, new: str) -> Callable[[GoldenCase], None]:
    def apply(case: GoldenCase) -> None:
        assert old in case.reference_answer
        case.reference_answer = case.reference_answer.replace(old, new)

    return apply


def put(field: str, value: object) -> Callable[[GoldenCase], None]:
    return lambda case: setattr(case, field, value)


@pytest.mark.parametrize(
    ("key", "mutate", "expected"),
    [
        # Evidence that does not match the database
        ("GC-001", change("value", "221 CV"), "no live claim"),
        ("GC-001", change("page_number", 2), "no live claim"),
        ("GC-001", change("source_url", "https://example.invalid"), "no live claim"),
        ("GC-001", change("trim", "Highline"), "not one of the case's variants"),
        ("GC-001", lambda c: setattr(c.variants[0], "engine", "TEST"), "no such exact variant"),
        ("GC-001", lambda c: c.variants.append(c.variants[0]), "listed twice"),
        ("GC-001", lambda c: c.evidence.append(c.evidence[0]), "cited twice"),
        # A contradiction that a person settled
        ("GC-015", change("value", "1398 cm³"), "no live claim"),
        ("GC-015", change("page_number", 2), "no live claim"),
        ("GC-015", change("role", "disputed"), "already settled"),
        ("GC-015", change("scope", "trim"), "must be 'model'"),
        ("GC-015", reword("1.395", "1.398"), "numbers without evidence: 1398"),
        ("GC-015", reword("no distingue versiones", "es oficial"), "'no distingue versiones'"),
        ("GC-015", reword("página 3", "página 2"), "cites page 2"),
        ("GC-015", reword("oficial", "sin resolver"), "no disputed claim is cited"),
        ("GC-001", put("category", "contradictory_sources"), "a fact that a person settled"),
        ("GC-001", change("role", "disputed"), "no other claim contradicts it"),
        # Limits that the answer must state
        ("GC-003", reword("no distingue versiones", "es oficial"), "'no distingue versiones'"),
        ("GC-010", reword("no distingue versiones", "es oficial"), "'no distingue versiones'"),
        ("GC-003", change("scope", "trim"), "must be 'model'"),
        ("GC-001", change("scope", "model"), "must be 'trim'"),
        ("GC-012", reword(" en nuestro sistema", ""), "must be limited to the evidence"),
        # Prose against evidence
        ("GC-001", reword("220 CV", "230 CV"), "numbers without evidence: 230"),
        ("GC-001", reword("220 CV", "mucha potencia"), "omits 220 CV"),
        ("GC-001", reword("página 1", "página 3"), "cites page 3"),
        ("GC-011", reword("otras fuentes", "otras fuentes (180 km/h)"), "without evidence: 180"),
        ("GC-019", reword("DSG de 7 velocidades", "DSG"), "must say 'DSG de 7 velocidades'"),
        ("GC-004", put("differences", []), "without evidence: 2.7"),
        (
            "GC-004",
            put("differences", [Difference(minuend=9.5, subtrahend=6.8, result=2.8)]),
            "wrong subtraction",
        ),
        (
            "GC-004",
            put("differences", [Difference(minuend=9.7, subtrahend=7, result=2.7)]),
            "not in the evidence",
        ),
        # Shape
        ("GC-001", put("reference_answer", None), "reference answer is required"),
        ("GC-001", put("criteria", []), "criterion is required"),
        ("GC-001", put("evidence_urls", []), "evidence_urls must match"),
        ("GC-001", put("expected_behavior", "abstain"), "missing or disputed"),
        ("GC-005", put("expected_behavior", "clarify"), "differ between trims"),
        ("GC-001", put("category", "missing_evidence"), "must cite a missing field"),
        ("GC-001", put("approved_by", "tester"), "only approved cases"),
    ],
)
def test_defects_are_reported(
    evidence: sqlite3.Connection,
    dataset: GoldenDataset,
    key: str,
    mutate: Callable[[GoldenCase], None],
    expected: str,
) -> None:
    case = pick(dataset, key)
    mutate(case)
    assert expected in "\n".join(validate_case(evidence, case))


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (claim_as_fact, "1398 cm³ is not verified, so it is not a fact"),
        (claim_as_fact, "contradicts 1398 cm³"),
        (lambda c: c.evidence.pop(), "every competing value must be cited"),
        (reword("sin resolver", "menor"), "must describe the contradiction"),
        (put("expected_behavior", "answer"), "verified facts only"),
    ],
)
def test_defects_of_an_open_dispute_are_reported(
    open_dispute: tuple[sqlite3.Connection, GoldenCase],
    mutate: Callable[[GoldenCase], None],
    expected: str,
) -> None:
    connection, case = open_dispute
    assert validate_case(connection, case) == []
    mutate(case)
    assert expected in "\n".join(validate_case(connection, case))


def test_settling_a_contradiction_invalidates_its_cases(
    evidence: sqlite3.Connection, open_dispute: tuple[sqlite3.Connection, GoldenCase]
) -> None:
    _, case = open_dispute
    assert any("already settled" in problem for problem in validate_case(evidence, case))


def test_reopening_the_review_invalidates_the_settled_case(
    evidence: sqlite3.Connection, dataset: GoldenDataset
) -> None:
    evidence.execute(
        "UPDATE technical_specification SET review_status = 'unreviewed', reviewed_by = NULL,"
        " reviewed_at = NULL WHERE spec_key = 'engine_displacement' AND value_number = 1398"
    )
    problems = validate_dataset(evidence, dataset)
    assert {key for key, _ in problems} == {"GC-015"}
    assert any("another live claim contradicts 1395" in problem for _, problem in problems)


def test_leaks_and_repeats_are_reported(
    evidence: sqlite3.Connection, dataset: GoldenDataset
) -> None:
    """Another trim's value of the same field is a leak too."""
    copy = pick(dataset, "GC-001").model_copy(deep=True, update={"case_key": "X", "split": "test"})
    copy.evidence[0].trim = copy.variants[0].trim = "Highline"
    dataset.cases.append(copy)
    problems = [problem for key, problem in validate_dataset(evidence, dataset) if key == "dataset"]
    assert any("repeated question" in p for p in problems)
    [leak] = [p for p in problems if "both splits" in p]
    assert leak.startswith("volkswagen-tiguan-allspace horsepower")
    assert "GC-001" in leak and leak.endswith("X")


# --- Command line


@pytest.fixture
def run(
    db_path: Path, dataset: GoldenDataset, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[..., int]:
    path = tmp_path / "golden.json"
    path.write_text(cli.dump_dataset(dataset), encoding="utf-8")

    def call(*args: str, token: str = "") -> int:
        monkeypatch.setattr("sys.stdin", io.StringIO(token + "\n"))
        options = ["--dataset", str(path), "--db", str(db_path), "--report", str(tmp_path / "r.md")]
        return cli.main([*options, *args])

    return call


@pytest.fixture
def token(evidence: sqlite3.Connection) -> str:
    return reviewers.issue_token(evidence, "Test Reviewer")


def saved(tmp_path: Path) -> GoldenDataset:
    return cli.load_dataset(tmp_path / "golden.json")


def test_validate_is_read_only_and_sets_the_exit_code(
    run: Callable[..., int], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "golden.json"
    before = path.read_bytes()
    assert run("validate") == 0
    assert "20 cases, 0 problems" in capsys.readouterr().out
    assert path.read_bytes() == before and not (tmp_path / "r.md").exists()
    path.write_text(path.read_text(encoding="utf-8").replace("220 CV", "221 CV"), encoding="utf-8")
    assert run("validate") == 1
    assert "GC-001: " in capsys.readouterr().err


def test_missing_database_is_not_created(tmp_path: Path) -> None:
    assert cli.main(["--db", str(tmp_path / "none.db"), "validate"]) == 1
    assert not (tmp_path / "none.db").exists()


def test_report_is_deterministic_and_complete(run: Callable[..., int], tmp_path: Path) -> None:
    assert run("report") == 0
    report = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert run("report") == 0
    assert (tmp_path / "r.md").read_text(encoding="utf-8") == report
    for case in saved(tmp_path).cases:
        assert f"### {case.case_key}\n" in report
        assert case.question in report and case.reference_answer in report
    assert "81 verified, 3 rejected, 0 unreviewed claims, and 45 missing" in report
    assert "20 draft, 0 approved" in report


def test_approval_changes_one_case(run: Callable[..., int], tmp_path: Path, token: str) -> None:
    before = saved(tmp_path)
    assert run("approve", "GC-002", token=token) == 0
    after = saved(tmp_path)
    case = pick(after, "GC-002")
    assert (case.status, case.approved_by) == ("approved", "Test Reviewer")
    assert case.approved_at and case.approved_content_sha256 == content_sha256(case)
    assert [c for c in after.cases if c.case_key != "GC-002"] == [
        c for c in before.cases if c.case_key != "GC-002"
    ]
    assert run("validate") == 0


@pytest.mark.parametrize("command", ["approve", "retire"])
def test_decisions_need_a_valid_token(
    run: Callable[..., int], tmp_path: Path, command: str
) -> None:
    before = (tmp_path / "golden.json").read_bytes()
    for wrong in ("", "wrong"):
        assert run(command, "GC-001", token=wrong) == 1
    assert (tmp_path / "golden.json").read_bytes() == before


def test_invalid_case_cannot_be_approved(
    run: Callable[..., int], tmp_path: Path, token: str, capsys: pytest.CaptureFixture[str]
) -> None:
    broken = saved(tmp_path)
    reword("220 CV", "230 CV")(pick(broken, "GC-001"))
    (tmp_path / "golden.json").write_text(cli.dump_dataset(broken), encoding="utf-8")
    assert run("approve", "GC-001", token=token) == 1
    assert "numbers without evidence: 230" in capsys.readouterr().err
    assert pick(saved(tmp_path), "GC-001").status == "draft"


def test_edits_after_approval_are_detected(
    run: Callable[..., int], tmp_path: Path, token: str, capsys: pytest.CaptureFixture[str]
) -> None:
    run("approve", "GC-001", token=token)
    edited = saved(tmp_path)
    pick(edited, "GC-001").question += " (editada)"
    (tmp_path / "golden.json").write_text(cli.dump_dataset(edited), encoding="utf-8")
    assert run("validate") == 1
    assert "changed after approval" in capsys.readouterr().err
    assert run("approve", "GC-001", token=token) == 1  # must be reopened first
    assert run("reopen", "GC-001", token=token) == 0
    assert run("approve", "GC-001", token=token) == 0
    assert run("validate") == 0


def test_approval_by_an_unknown_person_is_detected(
    evidence: sqlite3.Connection, dataset: GoldenDataset
) -> None:
    case = pick(dataset, "GC-001")
    case.status, case.approved_by, case.approved_at = "approved", "Nobody", "2000-01-01"
    case.approved_content_sha256 = content_sha256(case)
    assert validate_case(evidence, case) == [
        "approved by 'Nobody', who is not a registered reviewer"
    ]


def test_unknown_case(run: Callable[..., int], token: str) -> None:
    assert run("approve", "GC-999", token=token) == 1


# --- GC-015, revised after its approval


def test_gc_015_waits_for_a_new_approval() -> None:
    """If a person has approved it since, the approval must be newer than the last revision."""
    case = pick(cli.load_dataset(cli.DEFAULT_DATASET), "GC-015")
    first, last = case.revisions
    assert first.revised_at < last.previous_approval.approved_at < last.revised_at
    assert case.status == "draft" or case.approved_at > last.revised_at
    approved = {r.previous_approval.approved_content_sha256 for r in case.revisions}
    assert len(approved) == 2 and content_sha256(case) not in approved


def test_every_earlier_gc_015_is_kept() -> None:
    case = pick(cli.load_dataset(cli.DEFAULT_DATASET), "GC-015")
    first, last = (r.previous_approval for r in case.revisions)
    kept = pick(cli.load_dataset(HISTORY / "golden_dataset-0.4.0.json"), "GC-015")
    assert content_sha256(kept) == kept.approved_content_sha256 == last.approved_content_sha256
    assert (kept.approved_by, kept.approved_at) == (last.approved_by, last.approved_at)
    assert (kept.question, kept.split, kept.category) == (case.question, case.split, case.category)
    assert kept.revisions == case.revisions[:1]
    snapshots = (cli.REPO_ROOT / "data" / "evaluations").glob("2026122[45]*/golden_snapshot.json")
    old = [
        case
        for path in snapshots
        for case in cli.load_dataset(path).cases
        if case.case_key == "GC-015"
    ]
    assert old
    for case in old:
        assert content_sha256(case) == first.approved_content_sha256


def test_only_gc_015_changed_since_0_4_0() -> None:
    old = cli.load_dataset(HISTORY / "golden_dataset-0.4.0.json").cases
    new = cli.load_dataset(cli.DEFAULT_DATASET).cases
    changed = [a.case_key for a, b in zip(old, new, strict=True) if content_sha256(a) != content_sha256(b)]
    assert changed == ["GC-015"]


@pytest.mark.parametrize("leak", ["1.398 cm³", "1395 cm³", "1.398 o 1.395 cm³"])
def test_a_reference_answer_cannot_reveal_a_disputed_value(
    open_dispute: tuple[sqlite3.Connection, GoldenCase], leak: str
) -> None:
    connection, case = open_dispute
    case.reference_answer += f" Podría ser {leak}."
    assert "reveals a disputed value" in "\n".join(validate_case(connection, case))
