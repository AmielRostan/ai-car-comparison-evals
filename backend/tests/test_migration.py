import sqlite3
from pathlib import Path

from app.db.database import connect, init_db

V2_SCHEMA = Path(__file__).with_name("schema_v2.sql")


def structure(connection: sqlite3.Connection) -> set[tuple[str, str]]:
    return {
        (row["name"], row["sql"])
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
        assert after == {**before, "review_reason": None}
        assert structure(migrated) == structure(fresh)
        assert migrated.execute("PRAGMA user_version").fetchone()[0] == 3
        assert migrated.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        migrated.close()
        fresh.close()
