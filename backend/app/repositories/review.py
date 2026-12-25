import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime

from app.ingestion.documents import SPEC_KEYS
from app.ingestion.report import format_value
from app.reviewers import Reviewer
from app.schemas.review import (
    Conflict,
    DecisionRecord,
    DecisionRequest,
    MissingField,
    ReviewQueue,
    Source,
    Specification,
    Variant,
)


class SpecificationNotFound(Exception):
    pass


class DecisionRefused(Exception):
    """The decision does not fit the current state of the evidence."""


def _version(row: sqlite3.Row) -> str:
    """Changes whenever anything about the claim or its review changes."""
    return hashlib.sha256(json.dumps(list(row)).encode()).hexdigest()[:16]


def _contradicts(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    """Two live claims about the same field that give different values."""
    return (
        a["id"] != b["id"]
        and "rejected" not in (a["review_status"], b["review_status"])
        and any(a[c] != b[c] for c in ("value_number", "value_text", "unit"))
    )


def load_review_queue(connection: sqlite3.Connection) -> ReviewQueue:
    order = {key: position for position, key in enumerate(SPEC_KEYS)}
    rows = connection.execute("SELECT * FROM technical_specification").fetchall()
    rows.sort(
        key=lambda r: (
            r["vehicle_variant_id"],
            order.get(r["spec_key"], len(order)),
            r["spec_key"],
            r["id"],
        )
    )
    claims: dict[tuple[int, str], list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        if row["availability"] == "documented":
            claims[row["vehicle_variant_id"], row["spec_key"]].append(row)

    history: dict[int, list[DecisionRecord]] = defaultdict(list)
    for entry in connection.execute(
        """
        SELECT d.*, r.name AS reviewer
        FROM specification_decision d JOIN reviewer r ON r.id = d.reviewer_id
        ORDER BY d.id
        """
    ):
        history[entry["technical_specification_id"]].append(
            DecisionRecord(
                **{name: entry[name] for name in DecisionRecord.model_fields},
            )
        )

    copied = (
        "id", "spec_key", "original_text", "original_unit", "page_number", "source_locator",
        "source_excerpt", "extraction_method", "extraction_note", "review_status",
        "reviewed_by", "reviewed_at", "review_reason",
    )  # fmt: skip
    specifications = [
        Specification(
            **{name: row[name] for name in copied},
            version=_version(row),
            variant_id=row["vehicle_variant_id"],
            source_id=row["evidence_source_id"],
            label=SPEC_KEYS.get(row["spec_key"], row["spec_key"]),
            value=format_value(row),
            conflicts=[
                Conflict(
                    specification_id=other["id"],
                    value=format_value(other),
                    page_number=other["page_number"],
                    review_status=other["review_status"],
                )
                for other in claims[row["vehicle_variant_id"], row["spec_key"]]
                if _contradicts(row, other)
            ],
            history=history[row["id"]],
        )
        for row in rows
        if row["availability"] == "documented"
    ]
    missing = [
        MissingField(
            variant_id=row["vehicle_variant_id"],
            source_id=row["evidence_source_id"],
            spec_key=row["spec_key"],
            label=SPEC_KEYS.get(row["spec_key"], row["spec_key"]),
            explanation=row["extraction_note"],
        )
        for row in rows
        if row["availability"] == "missing"
    ]
    variants = [
        Variant(**dict(row))
        for row in connection.execute(
            """
            SELECT v.id, m.make || ' ' || m.name AS model, v.generation, v.model_year, v.engine,
                   v.transmission, v.trim_name AS trim, v.market_code
            FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
            WHERE v.id IN (SELECT vehicle_variant_id FROM technical_specification)
            ORDER BY v.id
            """
        )
    ]
    sources = [
        Source(**{**dict(row), "caveats": (row["caveats"] or "").splitlines()})
        for row in connection.execute(
            """
            SELECT id, title, file_name, url, captured_at, notes AS caveats FROM evidence_source
            WHERE id IN (SELECT evidence_source_id FROM technical_specification)
            ORDER BY id
            """
        )
    ]
    return ReviewQueue(
        variants=variants, sources=sources, specifications=specifications, missing_fields=missing
    )


def _check(connection: sqlite3.Connection, row: sqlite3.Row, request: DecisionRequest) -> None:
    if row["availability"] == "missing":
        raise DecisionRefused("This field is missing from the source. There is no value to review.")
    if _version(row) != request.version:
        raise DecisionRefused("This record changed since it was loaded. Reload and check it again.")
    pending = row["review_status"] == "unreviewed"
    if request.decision == "reopened":
        if pending:
            raise DecisionRefused("This record is already pending.")
        return
    if not pending:
        raise DecisionRefused(f"This record is already {row['review_status']}. Reopen it first.")
    if request.decision == "verified":
        if row["evidence_market_code"] != "AR":
            raise DecisionRefused("Evidence from another market cannot be verified for Argentina.")
        other = connection.execute(
            """
            SELECT * FROM technical_specification
            WHERE vehicle_variant_id = ? AND spec_key = ? AND id <> ?
              AND review_status = 'verified'
            """,
            (row["vehicle_variant_id"], row["spec_key"], row["id"]),
        ).fetchone()
        if other:
            raise DecisionRefused(
                f"{format_value(other)} (page {other['page_number']}) is already verified for "
                "this field. Reopen it before verifying another claim."
            )


def decide(
    connection: sqlite3.Connection,
    specification_id: int,
    request: DecisionRequest,
    reviewer: Reviewer,
) -> None:
    """Apply one explicit human decision and log it, or change nothing."""
    reason = request.reason or None
    decided_at = datetime.now(UTC).isoformat(timespec="seconds")
    with connection:
        # Take the write lock first so the checks still hold when we write.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM technical_specification WHERE id = ?", (specification_id,)
        ).fetchone()
        if row is None:
            raise SpecificationNotFound
        _check(connection, row, request)
        state = (
            ("unreviewed", None, None, None)
            if request.decision == "reopened"
            else (request.decision, reviewer.name, decided_at, reason)
        )
        connection.execute(
            """
            UPDATE technical_specification
            SET review_status = ?, reviewed_by = ?, reviewed_at = ?, review_reason = ?
            WHERE id = ?
            """,
            (*state, specification_id),
        )
        connection.execute(
            """
            INSERT INTO specification_decision (technical_specification_id, decision,
                                                reviewer_id, decided_at, reason, value_seen)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                specification_id,
                request.decision,
                reviewer.id,
                decided_at,
                reason,
                format_value(row),
            ),
        )
