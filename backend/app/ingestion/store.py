"""Write extracted documents to SQLite. Safe to repeat.

Unchanged records are left alone, including their first extraction time. Changed
records are updated only while they are pending; a human decision always stands.
"""

import sqlite3
from collections import Counter

from app.ingestion.extract import ExtractedDocument, ExtractedSpec, ExtractedVariant

SOURCE_TYPE = "manufacturer_document"
MARKET = "AR"
GENERATION = "not stated"  # no imported document names one
PUBLISHER = "Volkswagen"


def _save_source(
    connection: sqlite3.Connection,
    document: ExtractedDocument,
    source_url: str | None,
    captured_at: str,
    publisher: str,
) -> int:
    profile = document.profile
    connection.execute(
        """
        INSERT INTO evidence_source (source_type, url, file_name, title, publisher,
                                     market_code, captured_at, content_sha256, notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (content_sha256) WHERE file_name IS NOT NULL
        DO UPDATE SET url = coalesce(excluded.url, url), notes = excluded.notes
        WHERE review_status = 'unreviewed'
        """,
        (
            SOURCE_TYPE,
            source_url,
            profile.file_name,
            profile.title,
            publisher,
            MARKET,
            captured_at,
            profile.sha256,
            "\n".join(profile.document_notes),
        ),
    )
    row = connection.execute(
        "SELECT id FROM evidence_source WHERE content_sha256 = ? AND file_name IS NOT NULL",
        (profile.sha256,),
    ).fetchone()
    return row["id"]


def _save_variant(
    connection: sqlite3.Connection, model_id: int, source_id: int, variant: ExtractedVariant
) -> int:
    identity = (
        model_id,
        GENERATION,
        variant.model_year,
        variant.engine,
        variant.transmission,
        variant.trim,
        MARKET,
    )
    connection.execute(
        """
        INSERT INTO vehicle_variant (vehicle_model_id, generation, model_year, engine,
                                     transmission, trim_name, market_code, evidence_source_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT DO NOTHING
        """,
        (*identity, source_id),
    )
    row = connection.execute(
        """
        SELECT id FROM vehicle_variant
        WHERE vehicle_model_id = ? AND generation = ? AND model_year = ? AND engine = ?
          AND transmission = ? AND trim_name = ? AND market_code = ?
        """,
        identity,
    ).fetchone()
    return row["id"]


def _has_reviewed_claim(
    connection: sqlite3.Connection, variant_id: int, key: str, source_id: int
) -> bool:
    return (
        connection.execute(
            """
            SELECT 1 FROM technical_specification
            WHERE vehicle_variant_id = ? AND spec_key = ? AND evidence_source_id = ?
              AND review_status <> 'unreviewed'
            """,
            (variant_id, key, source_id),
        ).fetchone()
        is not None
    )


def _remove_superseded(
    connection: sqlite3.Connection, variant_id: int, source_id: int, specs: list[ExtractedSpec]
) -> int:
    """Drop claims the source no longer yields, unless a person ever decided on them."""
    current = {(spec.key, spec.page) for spec in specs}
    stale = [
        (row["id"],)
        for row in connection.execute(
            """
            SELECT id, spec_key, page_number FROM technical_specification
            WHERE vehicle_variant_id = ? AND evidence_source_id = ?
              AND review_status = 'unreviewed'
              AND id NOT IN (SELECT technical_specification_id FROM specification_decision)
            """,
            (variant_id, source_id),
        )
        if (row["spec_key"], row["page_number"]) not in current
    ]
    connection.executemany("DELETE FROM technical_specification WHERE id = ?", stale)
    return len(stale)


def _save_spec(
    connection: sqlite3.Connection,
    variant_id: int,
    source_id: int,
    spec: ExtractedSpec,
    extracted_at: str,
) -> str:
    """Return what happened: inserted, unchanged, updated or kept_reviewed."""
    value = spec.value
    columns = {
        "availability": "documented" if value else "missing",
        "value_text": value and value.text,
        "value_number": value and value.number,
        "unit": value and value.unit,
        "original_text": value and value.original_text,
        "original_unit": value and value.original_unit,
        "page_number": spec.page,
        "source_locator": spec.locator,
        "source_excerpt": spec.excerpt,
        "extraction_method": spec.method,
        "extraction_note": spec.note,
        "measurement_condition": spec.condition,
    }
    existing = connection.execute(
        """
        SELECT * FROM technical_specification
        WHERE vehicle_variant_id = ? AND spec_key = ? AND evidence_source_id = ?
          AND page_number IS ?
        """,
        (variant_id, spec.key, source_id, spec.page),
    ).fetchone()
    if (
        existing is None
        and value is None
        and _has_reviewed_claim(connection, variant_id, spec.key, source_id)
    ):
        return "kept_reviewed"  # the source cannot both give and lack a value
    if existing is None:
        row = {
            "vehicle_variant_id": variant_id,
            "spec_key": spec.key,
            "evidence_source_id": source_id,
            "source_type": SOURCE_TYPE,
            "evidence_market_code": MARKET,
            "extracted_at": extracted_at,
            **columns,
        }
        connection.execute(
            f"INSERT INTO technical_specification ({', '.join(row)})"
            f" VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )
        return "inserted"
    if all(existing[name] == new for name, new in columns.items()):
        return "unchanged"
    if existing["review_status"] != "unreviewed":
        return "kept_reviewed"
    columns["extracted_at"] = extracted_at
    connection.execute(
        f"UPDATE technical_specification SET {', '.join(f'{c} = ?' for c in columns)}"
        " WHERE id = ?",
        (*columns.values(), existing["id"]),
    )
    return "updated"


def save_document(
    connection: sqlite3.Connection,
    document: ExtractedDocument,
    *,
    source_url: str | None,
    captured_at: str,
    extracted_at: str,
    publisher: str = PUBLISHER,
) -> Counter[str]:
    """Save one document. The caller owns the transaction."""
    model = connection.execute(
        "SELECT id FROM vehicle_model WHERE slug = ?", (document.profile.model_slug,)
    ).fetchone()
    source_id = _save_source(connection, document, source_url, captured_at, publisher)
    outcome: Counter[str] = Counter()
    for variant in document.variants:
        variant_id = _save_variant(connection, model["id"], source_id, variant)
        specs = [*variant.specs, *variant.conflicting]
        if removed := _remove_superseded(connection, variant_id, source_id, specs):
            outcome["removed"] += removed
        for spec in specs:
            outcome[_save_spec(connection, variant_id, source_id, spec, extracted_at)] += 1
    return outcome
