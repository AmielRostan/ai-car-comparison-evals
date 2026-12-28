import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.db.database import connect, init_db
from app.ingestion.__main__ import main as run_import
from app.main import create_app


@pytest.fixture(scope="session")
def imported_db(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The real PDFs imported once, everything pending. Copy it; do not write to it."""
    folder = tmp_path_factory.mktemp("imported")
    assert run_import(["--db", str(folder / "t.db"), "--report", str(folder / "r.md")]) == 0
    return folder / "t.db"


@pytest.fixture(scope="session")
def reviewed_db(imported_db: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Everything verified except the contradictory Taos displacement. Copy it; do not write to it."""
    path = Path(shutil.copy(imported_db, tmp_path_factory.mktemp("reviewed") / "t.db"))
    connection = connect(path)
    with connection:
        connection.execute(
            """
            UPDATE technical_specification
            SET review_status = 'verified', reviewed_by = 'tester', reviewed_at = '2000-01-01'
            WHERE availability = 'documented' AND id NOT IN (
                SELECT s.id FROM technical_specification s
                JOIN technical_specification o ON o.vehicle_variant_id = s.vehicle_variant_id
                    AND o.spec_key = s.spec_key AND o.id <> s.id)
            """
        )
    connection.close()
    return path


@pytest.fixture(scope="session")
def settled_db(reviewed_db: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Like the real review: 1395 verified and 1398 rejected for the Taos. Do not write to it."""
    path = Path(shutil.copy(reviewed_db, tmp_path_factory.mktemp("settled") / "t.db"))
    connection = connect(path)
    with connection:
        for value, status in ((1395, "verified"), (1398, "rejected")):
            changed = connection.execute(
                "UPDATE technical_specification SET review_status = ?, reviewed_by = 'tester',"
                " reviewed_at = '2000-01-01' WHERE spec_key = 'engine_displacement'"
                " AND value_number = ? AND review_status = 'unreviewed'",
                (status, value),
            )
            assert changed.rowcount == 3
    connection.close()
    return path


@pytest.fixture(autouse=True)
def no_real_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test that forgets its fake model fails at once instead of calling Ollama."""
    monkeypatch.setenv("CAR_OLLAMA_URL", "http://127.0.0.1:9")


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def client(db_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(db_path)) as test_client:
        yield test_client


@pytest.fixture
def connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    init_db(db_path)
    database = connect(db_path)
    yield database
    database.close()
