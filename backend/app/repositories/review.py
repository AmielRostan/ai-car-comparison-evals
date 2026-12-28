import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime

from app.ingestion.documents import SPEC_KEYS
from app.ingestion.report import format_value
from app.reviewers import Reviewer
from app.wording import MEASUREMENT_CONDITIONS
from app.schemas.review import (
    BatchRequest,
    BatchResult,
    Conflict,
    DecisionRecord,
    DecisionRequest,
    MissingField,
    Model,
    ReviewQueue,
    Source,
    Specification,
    Variant,
)


class SpecificationNotFound(Exception):
    pass


class DecisionRefused(Exception):
    """The decision does not fit the current state of the evidence."""


# The vehicle and the document are part of what the reviewer saw, and ids can be used again.
CLAIMS = """
    SELECT s.*, v.vehicle_model_id, v.generation, v.model_year, v.engine, v.transmission,
           v.trim_name, e.content_sha256
    FROM technical_specification s JOIN vehicle_variant v ON v.id = s.vehicle_variant_id
    JOIN evidence_source e ON e.id = s.evidence_source_id
"""


def _version(row: sqlite3.Row) -> str:
    """Changes whenever anything about the claim or its review changes."""
    return hashlib.sha256(json.dumps(list(row)).encode()).hexdigest()[:16]


def _condition(row: sqlite3.Row) -> str | None:
    code = row["measurement_condition"]
    return code and MEASUREMENT_CONDITIONS.get(code, code)


def _contradicts(a: sqlite3.Row, b: sqlite3.Row) -> bool:
    """Two live claims about the same field that give different values."""
    return (
        a["id"] != b["id"]
        and "rejected" not in (a["review_status"], b["review_status"])
        and any(a[c] != b[c] for c in ("value_number", "value_text", "unit"))
    )


def _individual_reasons(
    row: sqlite3.Row, same_field: list[sqlite3.Row], decided_before: bool
) -> list[str]:
    """Why a pending claim needs a decision of its own. Empty if a batch may include it."""
    if row["review_status"] != "unreviewed":
        return []
    reasons = []
    if any(_contradicts(row, other) for other in same_field):
        reasons.append("Another claim gives a different value.")
    elif any(o["id"] != row["id"] and o["review_status"] != "rejected" for o in same_field):
        reasons.append("Another claim covers the same field.")
    if row["extraction_method"] != "pdf_text":
        reasons.append("It was read from a picture.")
    if row["extraction_note"]:
        reasons.append("It has a note to read.")
    elif row["measurement_condition"]:
        reasons.append("It holds only under a condition.")
    if decided_before:
        reasons.append("It was decided before and reopened.")
    return reasons


def load_review_queue(connection: sqlite3.Connection) -> ReviewQueue:
    order = {key: position for position, key in enumerate(SPEC_KEYS)}
    rows = connection.execute(CLAIMS).fetchall()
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
        "id", "spec_key", "unit", "original_text", "original_unit", "page_number", "source_locator",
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
            condition=_condition(row),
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
            individual_reasons=_individual_reasons(
                row, claims[row["vehicle_variant_id"], row["spec_key"]], row["id"] in history
            ),
            history=history.get(row["id"], []),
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
            SELECT v.id, m.slug AS model_slug, m.make || ' ' || m.name AS model, v.generation,
                   v.model_year, v.engine,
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
            SELECT id, title, file_name, url, captured_at, publisher, market_code, content_sha256,
                   notes AS caveats
            FROM evidence_source
            WHERE id IN (SELECT evidence_source_id FROM technical_specification)
            ORDER BY id
            """
        )
    ]
    models = [
        Model(slug=row["slug"], name=f"{row['make']} {row['name']}")
        for row in connection.execute("SELECT slug, make, name FROM vehicle_model ORDER BY id")
    ]
    return ReviewQueue(
        models=models,
        variants=variants,
        sources=sources,
        specifications=specifications,
        missing_fields=missing,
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


def _claim(connection: sqlite3.Connection, specification_id: int) -> sqlite3.Row:
    row = connection.execute(f"{CLAIMS} WHERE s.id = ?", (specification_id,)).fetchone()
    if row is None:
        raise SpecificationNotFound
    return row


def _seen(row: sqlite3.Row) -> str:
    condition = _condition(row)
    return format_value(row) + (f" ({condition})" if condition else "")


def record(
    connection: sqlite3.Connection,
    row: sqlite3.Row,
    decision: str,
    reviewer: Reviewer,
    decided_at: str,
    reason: str | None,
) -> int:
    """Store a decision that was already checked, and log it. The caller owns the transaction."""
    state = (
        ("unreviewed", None, None, None)
        if decision == "reopened"
        else (decision, reviewer.name, decided_at, reason)
    )
    connection.execute(
        """
        UPDATE technical_specification
        SET review_status = ?, reviewed_by = ?, reviewed_at = ?, review_reason = ?
        WHERE id = ?
        """,
        (*state, row["id"]),
    )
    logged = connection.execute(
        """
        INSERT INTO specification_decision (technical_specification_id, decision,
                                            reviewer_id, decided_at, reason, value_seen)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (row["id"], decision, reviewer.id, decided_at, reason, _seen(row)),
    )
    assert logged.lastrowid is not None
    return logged.lastrowid


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def decide(
    connection: sqlite3.Connection,
    specification_id: int,
    request: DecisionRequest,
    reviewer: Reviewer,
) -> None:
    """Apply one explicit human decision and log it, or change nothing."""
    with connection:
        # Take the write lock first so the checks still hold when we write.
        connection.execute("BEGIN IMMEDIATE")
        row = _claim(connection, specification_id)
        _check(connection, row, request)
        record(connection, row, request.decision, reviewer, now(), request.reason or None)


def verify_batch(
    connection: sqlite3.Connection, request: BatchRequest, reviewer: Reviewer
) -> BatchResult:
    """Verify every selected claim, each with its own record, or none of them."""
    wanted = {claim.id: claim.version for claim in request.claims}
    if len(wanted) != len(request.claims):
        raise DecisionRefused("A claim was selected twice.")
    reason = request.reason or None
    content = json.dumps([request.variant_id, sorted(wanted.items()), reason])
    digest = hashlib.sha256(content.encode()).hexdigest()
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        earlier = connection.execute(
            "SELECT * FROM review_batch WHERE batch_key = ?", (request.key,)
        ).fetchone()
        if earlier:
            if (earlier["request_sha256"], earlier["reviewer_id"]) != (digest, reviewer.id):
                raise DecisionRefused("This batch was already used for another selection.")
            return BatchResult(verified=len(wanted), repeated=True)
        decided_at = now()
        batch_id = connection.execute(
            "INSERT INTO review_batch (batch_key, request_sha256, reviewer_id, decided_at)"
            " VALUES (?, ?, ?, ?)",
            (request.key, digest, reviewer.id, decided_at),
        ).lastrowid
        for claim_id, version in wanted.items():
            row = _claim(connection, claim_id)
            name = SPEC_KEYS.get(row["spec_key"], row["spec_key"])
            if row["vehicle_variant_id"] != request.variant_id:
                raise DecisionRefused(f"{name}: this claim belongs to another variant.")
            try:
                _check(connection, row, DecisionRequest(decision="verified", version=version))
            except DecisionRefused as refusal:
                raise DecisionRefused(f"{name}: {refusal} Nothing was verified.") from None
            same_field = connection.execute(
                "SELECT * FROM technical_specification WHERE vehicle_variant_id = ?"
                " AND spec_key = ? AND availability = 'documented'",
                (row["vehicle_variant_id"], row["spec_key"]),
            ).fetchall()
            decided = connection.execute(
                "SELECT 1 FROM specification_decision WHERE technical_specification_id = ?",
                (claim_id,),
            ).fetchone()
            if reasons := _individual_reasons(row, same_field, decided is not None):
                raise DecisionRefused(
                    f"{name} needs its own decision. {' '.join(reasons)} Nothing was verified."
                )
            decision_id = record(connection, row, "verified", reviewer, decided_at, reason)
            connection.execute(
                "INSERT INTO review_batch_item (specification_decision_id, review_batch_id)"
                " VALUES (?, ?)",
                (decision_id, batch_id),
            )
    return BatchResult(verified=len(wanted), repeated=False)
