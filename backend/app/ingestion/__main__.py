"""Command line entry point: python -m app.ingestion"""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from app.config import REPO_ROOT, SPECS_DIR, get_db_path
from app.db.database import connect, init_db
from app.ingestion.documents import PROFILES
from app.ingestion.extract import ExtractionError, extract
from app.ingestion.report import build_report
from app.ingestion.store import save_document

DEFAULT_REPORT = REPO_ROOT / "data" / "reports" / "specification_review.md"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.ingestion",
        description="Import the local specification PDFs as records pending human review.",
    )
    parser.add_argument("--specs-dir", type=Path, default=SPECS_DIR)
    parser.add_argument("--db", type=Path, default=None, help="default: CAR_DB_PATH or data/local")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument(
        "--check", action="store_true", help="extract only; do not write a database or report"
    )
    args = parser.parse_args(argv)

    documents, problems = [], []
    for profile in PROFILES:
        path = args.specs_dir / profile.file_name
        try:
            documents.append(extract(path, profile))
        except FileNotFoundError:
            problems.append(f"{path} is missing")
        except ExtractionError as error:
            problems.append(str(error))
    if problems:
        for problem in problems:
            print(f"error: {problem}", file=sys.stderr)
        print("Nothing was imported.", file=sys.stderr)
        return 1

    if args.check:
        for document in documents:
            print(f"{document.profile.file_name}: {len(document.variants)} variants, ok")
        return 0

    provenance = json.loads((args.specs_dir / "sources.json").read_text(encoding="utf-8"))
    extracted_at = datetime.now(UTC).isoformat(timespec="seconds")
    db_path = args.db or get_db_path()
    init_db(db_path)
    connection = connect(db_path)
    try:
        with connection:  # all documents or none
            for document in documents:
                name = document.profile.file_name
                outcome = save_document(
                    connection, document, extracted_at=extracted_at, **provenance[name]
                )
                summary = ", ".join(f"{n} {what}" for what, n in sorted(outcome.items()))
                print(f"{name}: {len(document.variants)} variants; {summary}")
                if outcome["kept_reviewed"]:
                    print("  Reviewed records differ from the PDF and were left untouched.")
        report = build_report(connection)
    finally:
        connection.close()
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report, encoding="utf-8", newline="\n")
    print(f"Report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
