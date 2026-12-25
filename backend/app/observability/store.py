"""A local SQLite file for traces, feedback and proposed evaluation cases."""

import hmac
import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from app.observability.tracing import Trace, categorize, hash_token, prove_question

SCHEMA = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 1
Rating = Literal["up", "down"]
Reason = Literal["wrong_value", "wrong_vehicle", "missing_data", "bad_source", "unclear", "other"]
Decision = Literal["accepted", "dismissed"]

logger = logging.getLogger("app.observability")


class StoreError(Exception):
    """The file cannot be used, or the request does not apply to what it holds."""


class UnknownAnswer(StoreError):
    """No such answer, or it is not theirs. The two are not told apart."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class TraceStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def connect(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        """One short transaction. Writers wait for each other instead of failing."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            self._prepare(connection)
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.execute("COMMIT")
        except BaseException:
            if connection.in_transaction:
                connection.execute("ROLLBACK")
            raise
        finally:
            connection.close()

    def _prepare(self, connection: sqlite3.Connection) -> None:
        def version() -> int:
            return connection.execute("PRAGMA user_version").fetchone()[0]

        if version() == 0:
            script = SCHEMA.read_text(encoding="utf-8").replace("BEGIN;", "BEGIN IMMEDIATE;", 1)
            try:
                connection.executescript(script)
            except sqlite3.OperationalError:  # another process created it meanwhile
                if connection.in_transaction:
                    connection.execute("ROLLBACK")
        if version() != SCHEMA_VERSION:
            raise StoreError(f"{self.path.name} has schema version {version()}")

    # --- Traces

    def save(self, trace: Trace) -> None:
        """Never raises: an answer must not be lost because its trace could not be written."""
        try:
            with self.connect(write=True) as connection:
                self._insert(connection, trace)
            trace.saved = True
        except (sqlite3.Error, OSError, StoreError) as error:
            record = {
                "event": "trace_not_saved",
                "trace_id": trace.trace_id,
                "error": type(error).__name__,
            }
            logger.warning(json.dumps(record))

    def _insert(self, connection: sqlite3.Connection, trace: Trace) -> None:
        root = trace.root
        connection.execute(
            f"INSERT INTO trace VALUES ({', '.join('?' * 15)})",
            (
                trace.trace_id,
                trace.workflow,
                root.status,
                root.error_category,
                trace.started_at,
                root.duration_ms,
                root.attributes.get("mode"),
                root.attributes.get("retries", 0),
                trace.run_id,
                trace.judgment_id,
                trace.case_key,
                trace.origin_trace_id,
                trace.response_sha256,
                trace.feedback_token_sha256,
                trace.question_proof,
            ),
        )
        for position, span in enumerate(trace.spans):
            connection.execute(
                f"INSERT INTO span VALUES ({', '.join('?' * 10)})",
                (
                    span.span_id,
                    trace.trace_id,
                    span.parent_id,
                    position,
                    span.name,
                    round((span.started - root.started) * 1000, 2),
                    span.duration_ms,
                    span.status,
                    span.error_category,
                    json.dumps(span.attributes),
                ),
            )
            if span.name == "llm_generation":
                usage = span.usage
                connection.execute(
                    f"INSERT INTO llm_call VALUES ({', '.join('?' * 10)})",
                    (
                        span.span_id,
                        "judge" if trace.workflow == "judge" else "assistant",
                        "ollama",
                        (usage and usage.model) or span.attributes.get("model"),
                        usage and usage.prompt_tokens,
                        usage and usage.output_tokens,
                        usage and usage.total_ms,
                        usage and usage.load_ms,
                        usage and usage.prompt_ms,
                        usage and usage.output_ms,
                    ),
                )

    def rename(self, column: Literal["run_id", "judgment_id"], old: str, new: str) -> None:
        """A run got another name because its folder already existed."""
        try:
            with self.connect(write=True) as connection:
                connection.execute(f"UPDATE trace SET {column} = ? WHERE {column} = ?", (new, old))
        except (sqlite3.Error, OSError, StoreError) as error:
            logger.warning(json.dumps({"event": "trace_not_renamed", "error": categorize(error)}))

    # --- Feedback

    def _owned(self, connection: sqlite3.Connection, trace_id: str, token: str) -> sqlite3.Row:
        row = connection.execute("SELECT * FROM trace WHERE trace_id = ?", (trace_id,)).fetchone()
        expected = (row and row["feedback_token_sha256"]) or ""
        if not hmac.compare_digest(expected, hash_token(token)):
            raise UnknownAnswer("there is no such answer to rate")
        return row

    def rate(
        self, trace_id: str, token: str, rating: Rating, reason: Reason | None
    ) -> tuple[int, bool]:
        """Save or correct one opinion. Returns its revision and whether anything changed."""
        with self.connect(write=True) as connection:
            trace = self._owned(connection, trace_id, token)
            now = _now()
            known = connection.execute(
                "SELECT * FROM feedback WHERE trace_id = ?", (trace_id,)
            ).fetchone()
            if known and (known["rating"], known["reason"]) == (rating, reason):
                return known["revision"], False  # the same click, sent twice
            revision = known["revision"] + 1 if known else 1
            connection.execute(
                """
                INSERT INTO feedback VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (trace_id) DO UPDATE SET rating = excluded.rating,
                    reason = excluded.reason, revision = excluded.revision,
                    updated_at = excluded.updated_at
                """,
                (trace_id, trace["response_sha256"], rating, reason, revision, now),
            )
            connection.execute(
                "INSERT INTO feedback_revision VALUES (?, ?, ?, ?, ?)",
                (trace_id, revision, rating, reason, now),
            )
            if rating == "up":  # no longer a bad answer
                connection.execute(
                    "UPDATE candidate SET status = 'withdrawn', question = NULL"
                    " WHERE trace_id = ? AND status = 'proposed'",
                    (trace_id,),
                )
            return revision, True

    # --- Proposed evaluation cases

    def propose(self, trace_id: str, token: str, question: str) -> str:
        """Keep the question of a badly rated answer, for a person to look at."""
        with self.connect(write=True) as connection:
            trace = self._owned(connection, trace_id, token)
            if not hmac.compare_digest(trace["question_proof"], prove_question(token, question)):
                raise StoreError("this is not the question that was asked")
            rating = connection.execute(
                "SELECT rating FROM feedback WHERE trace_id = ?", (trace_id,)
            ).fetchone()
            if rating is None or rating["rating"] != "down":
                raise StoreError("only an answer rated as bad can be proposed")
            connection.execute(
                """
                INSERT INTO candidate (trace_id, status, question, proposed_at)
                VALUES (?, 'proposed', ?, ?)
                ON CONFLICT (trace_id) DO UPDATE SET status = 'proposed',
                    question = excluded.question, proposed_at = excluded.proposed_at
                WHERE status = 'withdrawn'
                """,
                (trace_id, question, _now()),
            )
            return connection.execute(
                "SELECT status FROM candidate WHERE trace_id = ?", (trace_id,)
            ).fetchone()["status"]

    def decide(self, trace_id: str, decision: Decision, reviewer: str) -> None:
        with self.connect(write=True) as connection:
            changed = connection.execute(
                """
                UPDATE candidate SET status = ?1, decided_by = ?2, decided_at = ?3,
                    question = CASE WHEN ?1 = 'accepted' THEN question END
                WHERE trace_id = ?4 AND status = 'proposed'
                """,
                (decision, reviewer, _now(), trace_id),
            )
            if not changed.rowcount:
                raise StoreError("this answer is not waiting for a decision")
