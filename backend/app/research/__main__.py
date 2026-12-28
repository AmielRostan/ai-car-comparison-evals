"""Command line entry point: python -m app.research"""

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from app.config import DEFAULT_DB_PATH, REPO_ROOT, SPECS_DIR, get_db_path
from app.db.database import connect, connect_read_only, init_db
from app.ingestion.extract import ExtractionError
from app.research.claims import extract_document, save_claims
from app.research.documents import DOCUMENTS
from app.research.integrate import apply_plan, build_plan
from app.research.integration_report import build_integration_report
from app.research.listings import save_listings
from app.research.manifest import MANIFEST_PATH, Manifest, load_manifest
from app.research.report import build_report

DEFAULT_CLAIMS_DB = DEFAULT_DB_PATH.with_name("research_claims.db")
DEFAULT_REPORT = REPO_ROOT / "data" / "reports" / "market_expansion.md"
DEFAULT_INTEGRATION_REPORT = DEFAULT_REPORT.with_name("research_integration.md")


def _import_listings(manifest: Manifest, db_path: Path) -> int:
    init_db(db_path)
    connection = connect(db_path)
    try:
        with connection:  # all adverts or none
            outcome = save_listings(connection, manifest)
    finally:
        connection.close()
    print(f"Listings in {db_path}: {dict(sorted(outcome.items()))}")
    return 0


def _import_claims(manifest: Manifest, db_path: Path, specs_dir: Path) -> int:
    if db_path.resolve() == get_db_path().resolve():
        print("error: claims need their own database, not the assistant's. Use 'integrate' to copy them there.", file=sys.stderr)
        return 1
    sources = {source.id: source for model in manifest.models for source in model.sources}
    ready, absent = [], []
    for document in DOCUMENTS:
        path = specs_dir / document.file_name
        if path.is_file():
            ready.append((sources[document.source_id], extract_document(path, document)))
        else:
            absent.append((document, sources[document.source_id]))
    now = datetime.now(UTC).isoformat(timespec="seconds")
    init_db(db_path)
    connection = connect(db_path)
    try:
        with connection:  # all documents or none
            for source, extracted in ready:
                outcome = save_claims(
                    connection,
                    extracted,
                    source,
                    captured_at=manifest.researched_on.isoformat(),
                    extracted_at=now,
                )
                print(f"{extracted.profile.file_name}: {dict(sorted(outcome.items()))}")
    finally:
        connection.close()
    for document, source in absent:
        print(f"skipped, no local copy: {document.file_name} (from {source.url})")
    print(f"Claims, all pending review, in {db_path}")
    return 0


def _integrate(
    manifest: Manifest, claims_db: Path, db_path: Path, specs_dir: Path, report: Path, check: bool
) -> int:
    if claims_db.resolve() == db_path.resolve():
        print("error: the claims and the main database are the same file.", file=sys.stderr)
        return 1
    for path in (claims_db, db_path) if check else (claims_db,):
        if not path.is_file():
            print(f"error: {path} does not exist.", file=sys.stderr)
            return 1
    if not check:
        init_db(db_path)
    claims = connect_read_only(claims_db)
    connection = connect_read_only(db_path) if check else connect(db_path)
    try:
        with connection:  # everything that qualifies or nothing
            if not check:
                connection.execute("BEGIN IMMEDIATE")
            plan = build_plan(claims, connection, manifest, specs_dir)
            outcome = {} if check else apply_plan(connection, plan)
        moved = sum(claim.moves and bool(claim.value) for claim in plan.claims)
        held = sum(not claim.moves and bool(claim.value) for claim in plan.claims)
        print(f"{moved} claims qualify, {held} stay quarantined.")
        if check:
            print("Nothing was written.")
            return 0
        text = build_integration_report(plan, connection, manifest)
    finally:
        connection.close()
        claims.close()
    print(f"Records in {db_path}, all new ones pending review: {dict(sorted(outcome.items()))}")
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(text, encoding="utf-8", newline="\n")
    print(f"Report: {report}")
    return 0


def _write_report(manifest: Manifest, claims_db: Path, report: Path) -> int:
    claims = connect_read_only(claims_db) if claims_db.is_file() else None
    try:
        text = build_report(manifest, claims)
    finally:
        if claims:
            claims.close()
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(text, encoding="utf-8", newline="\n")
    print(f"Report: {report}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.research", description="Research on vehicles not covered yet."
    )
    parser.add_argument("--manifest", type=Path, default=MANIFEST_PATH)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="validate the manifest; write nothing")
    listings = commands.add_parser("import-listings", help="store asking prices as unreviewed")
    listings.add_argument("--db", type=Path, help="default: CAR_DB_PATH or data/local")
    claims = commands.add_parser("import-claims", help="store the sheets' values as unreviewed")
    claims.add_argument("--db", type=Path, default=DEFAULT_CLAIMS_DB)
    claims.add_argument("--specs-dir", type=Path, default=SPECS_DIR)
    integrate = commands.add_parser(
        "integrate", help="copy the claims with an exact variant to the main database, unreviewed"
    )
    integrate.add_argument("--claims-db", type=Path, default=DEFAULT_CLAIMS_DB)
    integrate.add_argument("--db", type=Path, help="default: CAR_DB_PATH or data/local")
    integrate.add_argument("--specs-dir", type=Path, default=SPECS_DIR)
    integrate.add_argument("--report", type=Path, default=DEFAULT_INTEGRATION_REPORT)
    integrate.add_argument("--check", action="store_true", help="only count; write nothing")
    report = commands.add_parser("report", help="write the Markdown report")
    report.add_argument("--claims-db", type=Path, default=DEFAULT_CLAIMS_DB)
    report.add_argument("--output", type=Path, default=DEFAULT_REPORT)
    args = parser.parse_args(argv)

    try:
        manifest = load_manifest(args.manifest)
        if args.command == "import-listings":
            return _import_listings(manifest, args.db or get_db_path())
        if args.command == "import-claims":
            return _import_claims(manifest, args.db, args.specs_dir)
        if args.command == "integrate":
            return _integrate(
                manifest,
                args.claims_db,
                args.db or get_db_path(),
                args.specs_dir,
                args.report,
                args.check,
            )
        if args.command == "report":
            return _write_report(manifest, args.claims_db, args.output)
    except (OSError, ValidationError, ExtractionError, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"{args.manifest.name}: {len(manifest.models)} models, ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
