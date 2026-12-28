import re
import sqlite3
from pathlib import Path

from app.db.database import connect, init_db
from app.research.documents import CAPTIVA, DOCUMENTS
from app.wording import MEASUREMENT_CONDITIONS

V2_SCHEMA = Path(__file__).with_name("schema_v2.sql")


def structure(connection: sqlite3.Connection) -> set[tuple[str, str]]:
    """Without comments and spacing, which ALTER TABLE does not reproduce."""
    return {
        (row["name"], re.sub(r"\s+", "", re.sub(r"--.*", "", row["sql"])))
        for row in connection.execute("SELECT name, sql FROM sqlite_master WHERE sql IS NOT NULL")
    }


def test_version_2_database_keeps_its_records_and_decisions(tmp_path: Path) -> None:
    old = connect(tmp_path / "old.db")
    old.executescript(V2_SCHEMA.read_text(encoding="utf-8"))
    old.executescript(
        """
        INSERT INTO vehicle_model (id, slug, make, name, candidate_year_from)
            VALUES (1, 'test', 'TEST', 'TEST', 2000);
        INSERT INTO evidence_source (id, source_type, url, market_code, captured_at)
            VALUES (1, 'manufacturer_document', 'https://example.invalid', 'AR', '2000-01-01');
        INSERT INTO vehicle_variant (id, vehicle_model_id, generation, model_year, engine,
                                     transmission, trim_name)
            VALUES (1, 1, 'TEST', 2000, 'TEST', 'TEST', 'TEST');
        INSERT INTO technical_specification (id, vehicle_variant_id, spec_key, value_number,
            evidence_source_id, source_type, evidence_market_code, review_status, reviewed_by,
            reviewed_at)
            VALUES (7, 1, 'test', 1.5, 1, 'manufacturer_document', 'AR', 'verified', 'someone',
                    '2000-01-02');
        """
    )
    before = dict(old.execute("SELECT * FROM technical_specification").fetchone())
    old.close()

    init_db(tmp_path / "old.db")
    init_db(tmp_path / "new.db")

    migrated, fresh = connect(tmp_path / "old.db"), connect(tmp_path / "new.db")
    try:
        after = dict(migrated.execute("SELECT * FROM technical_specification").fetchone())
        assert after == {**before, "review_reason": None, "measurement_condition": None}
        assert structure(migrated) == structure(fresh)
        assert migrated.execute("PRAGMA user_version").fetchone()[0] == 5
        assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        migrated.close()
        fresh.close()


def test_printed_conditions_are_added_only_to_pending_values(tmp_path: Path) -> None:
    path = tmp_path / "v4.db"
    init_db(path)
    old = connect(path)
    old.executescript(
        f"""
        ALTER TABLE technical_specification DROP COLUMN measurement_condition;
        PRAGMA user_version = 4;
        INSERT INTO evidence_source (id, source_type, url, market_code, captured_at, content_sha256)
            VALUES (1, 'manufacturer_document', 'https://example.invalid/1', 'AR', '2000-01-01',
                    '{CAPTIVA.sha256}'),
                   (2, 'manufacturer_document', 'https://example.invalid/2', 'AR', '2000-01-01',
                    '{"0" * 64}');
        INSERT INTO vehicle_variant (id, vehicle_model_id, generation, model_year, engine,
                                     transmission, trim_name) VALUES (1, 1, 'x', 2000, 'x', 'x', 'x');
        """
    )
    insert = (
        "INSERT INTO technical_specification (vehicle_variant_id, spec_key, availability,"
        " value_number, evidence_source_id, source_type, evidence_market_code, review_status,"
        " reviewed_by, reviewed_at, extraction_note)"
        " VALUES (1, ?, ?, ?, ?, 'manufacturer_document', 'AR', ?, ?, ?, 'a note')"
    )
    pending, decided = ("unreviewed", None, None), ("verified", "someone", "2000-01-02")
    with old:
        old.execute(insert, ("width", "documented", 1, 1, *pending))
        old.execute(insert, ("height", "documented", 2, 1, *decided))
        old.execute(insert, ("luggage_capacity", "missing", None, 1, *pending))
        old.execute(insert, ("length", "documented", 3, 1, *pending))
        old.execute(insert, ("width", "documented", 4, 2, *pending))
    query = "SELECT * FROM technical_specification ORDER BY id"
    before = [dict(row) for row in old.execute(query)]
    old.close()

    init_db(path)
    migrated = connect(path)
    after = [dict(row) for row in migrated.execute(query)]
    migrated.close()
    conditions = [row.pop("measurement_condition") for row in after]
    assert after == before
    assert conditions == ["without_mirrors", None, None, None, None]


def test_the_migration_and_the_sheets_agree() -> None:
    """The conditions are written in both places, because a migration must never change."""
    folder = Path(__file__).parents[1] / "app" / "db" / "migrations"
    sql = (folder / "v4_to_v5.sql").read_text(encoding="utf-8")
    listed = set(re.findall(r"\('(\w{64})', '(\w+)', '(\w+)'\)", sql))
    assert listed == {(d.sha256, key, c) for d in DOCUMENTS for key, c in d.conditions.items()}
    assert {condition for _, _, condition in listed} == set(MEASUREMENT_CONDITIONS)
