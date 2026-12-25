"""Reviewer access: python -m app.reviewers "Your name"

Only a person who can run this command gets a token, and only a token holder can
decide on evidence. The database keeps a hash, so a lost token cannot be recovered;
running the command again for the same name replaces it.
"""

import argparse
import hashlib
import secrets
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from app.config import get_db_path
from app.db.database import connect, init_db


@dataclass(frozen=True)
class Reviewer:
    id: int
    name: str


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(connection: sqlite3.Connection, name: str) -> str:
    name = " ".join(name.split())
    if not name:
        raise ValueError("a reviewer name is required")
    token = secrets.token_urlsafe(24)
    with connection:
        connection.execute(
            """
            INSERT INTO reviewer (name, token_sha256) VALUES (?, ?)
            ON CONFLICT (name) DO UPDATE SET token_sha256 = excluded.token_sha256
            """,
            (name, _hash(token)),
        )
    return token


def find_reviewer(connection: sqlite3.Connection, token: str) -> Reviewer | None:
    row = connection.execute(
        "SELECT id, name FROM reviewer WHERE token_sha256 = ?", (_hash(token),)
    ).fetchone()
    return Reviewer(row["id"], row["name"]) if row else None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.reviewers", description="Create or replace a reviewer's access token."
    )
    parser.add_argument("name", help="recorded with every decision")
    parser.add_argument("--db", type=Path, default=None, help="default: CAR_DB_PATH or data/local")
    args = parser.parse_args(argv)
    if not args.name.strip():
        parser.error("name must not be empty")
    db_path = args.db or get_db_path()
    init_db(db_path)
    connection = connect(db_path)
    try:
        token = issue_token(connection, args.name)
    finally:
        connection.close()
    print(f"Reviewer: {' '.join(args.name.split())}")
    print(f"Access token (shown once): {token}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
