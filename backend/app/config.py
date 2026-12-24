import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "local" / "car_comparison.db"


def get_db_path() -> Path:
    """Database location; override with the CAR_DB_PATH environment variable."""
    override = os.environ.get("CAR_DB_PATH")
    return Path(override) if override else DEFAULT_DB_PATH
