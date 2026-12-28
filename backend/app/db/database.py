import sqlite3
from pathlib import Path

from app.db.seed import seed_vehicle_models

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 5
MIGRATIONS = {  # by starting version; each one goes up by one
    2: SCHEMA_PATH.parent / "migrations" / "v2_to_v3.sql",
    3: SCHEMA_PATH.parent / "migrations" / "v3_to_v4.sql",
    4: SCHEMA_PATH.parent / "migrations" / "v4_to_v5.sql",
}


def connect(db_path: Path) -> sqlite3.Connection:
    # FastAPI may open, use and close one request's connection on different
    # worker threads. Each request has its own connection, so this is safe.
    connection = sqlite3.connect(db_path, check_same_thread=False)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def connect_read_only(db_path: Path) -> sqlite3.Connection:
    """SQLite itself refuses any write through this connection."""
    connection = sqlite3.connect(
        f"{db_path.resolve().as_uri()}?mode=ro", uri=True, check_same_thread=False
    )
    connection.row_factory = sqlite3.Row
    return connection


def init_db(db_path: Path) -> None:
    """Create or migrate the schema if needed and seed candidates. Safe to run repeatedly."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = connect(db_path)
    try:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            connection.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        elif version in MIGRATIONS:
            for step in range(version, SCHEMA_VERSION):
                connection.executescript(MIGRATIONS[step].read_text(encoding="utf-8"))
        elif version != SCHEMA_VERSION:
            raise RuntimeError(
                f"{db_path} has schema version {version}, expected {SCHEMA_VERSION}. "
                "Migrate it, or delete it if it holds nothing worth keeping."
            )
        with connection:
            seed_vehicle_models(connection)
    finally:
        connection.close()
