"""Command line entry point: python -m app.golden"""

import argparse
import getpass
import json
import sqlite3
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import REPO_ROOT, get_db_path
from app.db.database import SCHEMA_VERSION, connect
from app.golden.report import build_report
from app.golden.validate import content_sha256, validate_case, validate_dataset
from app.reviewers import find_reviewer
from app.schemas.golden import GoldenDataset

DEFAULT_DATASET = REPO_ROOT / "data" / "golden" / "golden_dataset.json"
DEFAULT_REPORT = REPO_ROOT / "data" / "reports" / "golden_review.md"
DECISIONS = {"approve": "approved", "reopen": "draft", "retire": "retired"}


class CommandError(Exception):
    pass


def load_dataset(path: Path) -> GoldenDataset:
    try:
        return GoldenDataset.model_validate_json(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise CommandError(f"{path} does not exist") from None
    except ValidationError as error:
        raise CommandError(f"{path.name} does not match the schema:\n{error}") from None


def dump_dataset(dataset: GoldenDataset) -> str:
    return json.dumps(dataset.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


def open_evidence(path: Path) -> sqlite3.Connection:
    """Open the database for reading. Never creates or migrates it."""
    if not path.is_file():
        raise CommandError(f"{path} does not exist. Import and review specifications first.")
    connection = connect(path)
    connection.execute("PRAGMA query_only = ON")
    version = connection.execute("PRAGMA user_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        connection.close()
        raise CommandError(f"{path} has schema version {version}. Start the backend to upgrade it.")
    return connection


def ask_token() -> str:
    # Some Git Bash terminals give Python a pipe, where hidden input would hang.
    if sys.stdin.isatty():
        return getpass.getpass("Reviewer access token: ")
    print("Reviewer access token: ", end="", file=sys.stderr, flush=True)
    return sys.stdin.readline()


def decide(
    connection: sqlite3.Connection, dataset: GoldenDataset, case_key: str, command: str
) -> str:
    """Apply one decision to one case in memory, as the holder of a reviewer token."""
    case = next((c for c in dataset.cases if c.case_key == case_key), None)
    if case is None:
        raise CommandError(f"no case {case_key!r}")
    target = DECISIONS[command]
    if case.status == target:
        raise CommandError(f"{case_key} is already {target}")
    if command != "reopen" and case.status != "draft":
        raise CommandError(f"{case_key} is {case.status}; reopen it first")
    if command == "approve":
        if problems := validate_case(connection, case):
            raise CommandError(f"{case_key} is not valid:\n  " + "\n  ".join(problems))
        print(f"Question: {case.question}\nExpected: {case.expected_behavior}")
        print(f"Reference answer: {case.reference_answer}")
    reviewer = find_reviewer(connection, ask_token().strip())
    if reviewer is None:
        raise CommandError("this access token is not valid; nothing was changed")
    approved = command == "approve"
    case.status = target
    case.approved_by = reviewer.name if approved else None
    case.approved_at = datetime.now(UTC).isoformat(timespec="seconds") if approved else None
    case.approved_content_sha256 = content_sha256(case) if approved else None
    return f"{case_key} is now {target} (decided by {reviewer.name})"


def run(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.dataset)
    connection = open_evidence(args.db or get_db_path())
    try:
        if args.command == "validate":
            problems = validate_dataset(connection, dataset)
            for key, problem in problems:
                print(f"{key}: {problem}", file=sys.stderr)
            print(f"{len(dataset.cases)} cases, {len(problems)} problems")
            return 1 if problems else 0
        if args.command in DECISIONS:
            message = decide(connection, dataset, args.case_key, args.command)
            args.dataset.write_text(dump_dataset(dataset), encoding="utf-8", newline="\n")
            print(message)
        report = build_report(connection, dataset)
    finally:
        connection.close()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8", newline="\n")
    print(f"Report: {args.report}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.golden", description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--db", type=Path, default=None, help="default: CAR_DB_PATH or data/local")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("validate", help="check every case against the evidence; writes nothing")
    commands.add_parser("report", help="write the review report")
    for name, text in (
        ("approve", "approve one draft case; asks for your reviewer token"),
        ("reopen", "return one case to draft so it can be edited"),
        ("retire", "take one draft case out of use, keeping it in the file"),
    ):
        commands.add_parser(name, help=text).add_argument("case_key")
    # Windows terminals may default to a code page without '³' or '−'.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        return run(parser.parse_args(argv))
    except CommandError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
