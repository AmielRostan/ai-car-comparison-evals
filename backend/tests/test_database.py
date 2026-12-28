import sqlite3
from pathlib import Path

import pytest

from app.db.database import connect, init_db

# Placeholder values below are test fixtures, not vehicle data.
REVIEWED = {"review_status": "verified", "reviewed_by": "tester", "reviewed_at": "2000-01-01"}


def insert(connection: sqlite3.Connection, table: str, **values: object) -> int:
    columns = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    cursor = connection.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(values.values())
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def add_source(connection: sqlite3.Connection, source_type: str, market: str = "AR") -> int:
    return insert(
        connection,
        "evidence_source",
        source_type=source_type,
        url=f"https://example.invalid/{source_type}/{market}",
        market_code=market,
        captured_at="2000-01-01",
    )


def add_variant(connection: sqlite3.Connection, model_id: int = 1, **values: object) -> int:
    identity = {
        "generation": "TEST",
        "model_year": 2000,
        "engine": "TEST",
        "transmission": "TEST",
        "trim_name": "TEST",
    }
    return insert(
        connection, "vehicle_variant", vehicle_model_id=model_id, **{**identity, **values}
    )


def add_spec(
    connection: sqlite3.Connection,
    variant_id: int,
    source_id: int,
    source_type: str = "manufacturer_document",
    market: str = "AR",
    **values: object,
) -> int:
    return insert(
        connection,
        "technical_specification",
        vehicle_variant_id=variant_id,
        spec_key="test_key",
        value_text="TEST",
        evidence_source_id=source_id,
        source_type=source_type,
        evidence_market_code=market,
        **values,
    )


def test_only_vehicle_models_are_seeded(connection: sqlite3.Connection) -> None:
    tables = [
        row["name"]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    counts = {t: connection.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}
    assert counts == {
        "vehicle_model": 11,
        "vehicle_variant": 0,
        "technical_specification": 0,
        "market_listing": 0,
        "evidence_source": 0,
        "owner_review": 0,
        "golden_evaluation_case": 0,
        "golden_case_evidence": 0,
        "golden_case_variant": 0,
        "human_judgment": 0,
        "reviewer": 0,
        "specification_decision": 0,
        "mapping_decision": 0,
        "review_batch": 0,
        "review_batch_item": 0,
    }


def test_init_is_idempotent_and_keeps_edits(db_path: Path) -> None:
    init_db(db_path)
    with connect(db_path) as connection:
        connection.execute("UPDATE vehicle_model SET review_status = 'rejected' WHERE id = 1")
    connection.close()

    init_db(db_path)
    connection = connect(db_path)
    rows = connection.execute("SELECT review_status FROM vehicle_model ORDER BY id").fetchall()
    connection.close()
    assert len(rows) == 11
    assert rows[0]["review_status"] == "rejected"


def test_unknown_schema_version_is_refused(db_path: Path) -> None:
    connection = connect(db_path)
    connection.execute("PRAGMA user_version = 99")
    connection.close()
    with pytest.raises(RuntimeError, match="schema version 99"):
        init_db(db_path)


@pytest.mark.parametrize("source_type", ["owner_forum", "marketplace_listing"])
def test_opinions_and_listings_cannot_back_specifications(
    connection: sqlite3.Connection, source_type: str
) -> None:
    variant_id = add_variant(connection)
    source_id = add_source(connection, source_type)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_spec(connection, variant_id, source_id, source_type)
    # Mislabelling the source type does not get around the rule.
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        add_spec(connection, variant_id, source_id, "manufacturer_document")


def test_foreign_market_evidence_cannot_be_verified(connection: sqlite3.Connection) -> None:
    variant_id = add_variant(connection)
    source_id = add_source(connection, "manufacturer_document", market="BR")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_spec(connection, variant_id, source_id, market="BR", **REVIEWED)
    add_spec(connection, variant_id, source_id, market="BR")


def test_conflicting_claims_allow_one_verified_value(connection: sqlite3.Connection) -> None:
    variant_id = add_variant(connection)
    first = add_source(connection, "manufacturer_document")
    second = add_source(connection, "manufacturer_website")
    add_spec(connection, variant_id, first, **REVIEWED)
    spec_id = add_spec(connection, variant_id, second, "manufacturer_website")
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        connection.execute(
            "UPDATE technical_specification SET review_status = 'verified',"
            " reviewed_by = 'tester', reviewed_at = '2000-01-01' WHERE id = ?",
            (spec_id,),
        )


def test_variant_needs_evidence_before_verification(connection: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_variant(connection, **REVIEWED)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        add_variant(connection, officially_sold="yes")
    source_id = add_source(connection, "manufacturer_document")
    add_variant(connection, officially_sold="yes", evidence_source_id=source_id, **REVIEWED)


def test_listing_variant_must_belong_to_listing_model(connection: sqlite3.Connection) -> None:
    variant_id = add_variant(connection, model_id=1)
    listing = {
        "vehicle_variant_id": variant_id,
        "variant_match_status": "exact",
        "evidence_source_id": add_source(connection, "marketplace_listing"),
        "advertised_title": "TEST",
        "asking_price": 1,
        "currency": "USD",
        "observed_at": "2000-01-01",
    }
    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        insert(connection, "market_listing", vehicle_model_id=2, **listing)
    insert(connection, "market_listing", vehicle_model_id=1, **listing)


def test_owner_review_can_stay_unmatched_to_a_variant(connection: sqlite3.Connection) -> None:
    source_id = add_source(connection, "owner_forum")
    review = {
        "vehicle_model_id": 1,
        "evidence_source_id": source_id,
        "source_type": "owner_forum",
        "opinion_text": "TEST",
    }
    insert(connection, "owner_review", **review)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        insert(connection, "owner_review", variant_match_status="exact", **review)
