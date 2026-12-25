-- Operational data, kept apart from the evidence database. Rationale: docs/observability.md
-- No question, prompt or answer is stored here, except candidate.question, which the user
-- sends on purpose.

BEGIN;

CREATE TABLE trace (
    trace_id              TEXT PRIMARY KEY CHECK (length(trace_id) = 32),
    workflow              TEXT NOT NULL CHECK (workflow IN ('chat', 'evaluation', 'judge')),
    status                TEXT NOT NULL CHECK (status IN ('ok', 'error', 'rejected')),
    error_category        TEXT,
    started_at            TEXT NOT NULL,
    duration_ms           REAL NOT NULL,
    mode                  TEXT,  -- how the answer was made; see docs/assistant.md
    retries               INTEGER NOT NULL DEFAULT 0,
    run_id                TEXT,
    judgment_id           TEXT,
    case_key              TEXT,
    origin_trace_id       TEXT,  -- the assistant trace that was judged; it may be on another machine
    response_sha256       TEXT,
    feedback_token_sha256 TEXT,
    question_proof        TEXT
) STRICT;
CREATE INDEX trace_by_time ON trace (started_at);

CREATE TABLE span (
    span_id        TEXT PRIMARY KEY CHECK (length(span_id) = 16),
    trace_id       TEXT NOT NULL REFERENCES trace (trace_id) ON DELETE CASCADE,
    parent_id      TEXT REFERENCES span (span_id) DEFERRABLE INITIALLY DEFERRED,
    position       INTEGER NOT NULL,
    name           TEXT NOT NULL,
    start_ms       REAL NOT NULL,  -- since the trace started
    duration_ms    REAL NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('ok', 'error', 'rejected')),
    error_category TEXT,
    attributes     TEXT NOT NULL CHECK (json_valid(attributes)),
    UNIQUE (trace_id, position)
) STRICT;

-- NULL means that the server did not report the number. It is never estimated.
CREATE TABLE llm_call (
    span_id       TEXT PRIMARY KEY REFERENCES span (span_id) ON DELETE CASCADE,
    role          TEXT NOT NULL CHECK (role IN ('assistant', 'judge')),
    provider      TEXT NOT NULL,
    model         TEXT,
    prompt_tokens INTEGER CHECK (prompt_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    total_ms      REAL,  -- the next four are Ollama's own measurements
    load_ms       REAL,
    prompt_ms     REAL,
    output_ms     REAL
) STRICT;

-- The current opinion about one answer. Every version is in feedback_revision.
CREATE TABLE feedback (
    trace_id        TEXT PRIMARY KEY REFERENCES trace (trace_id) ON DELETE CASCADE,
    response_sha256 TEXT NOT NULL,
    rating          TEXT NOT NULL CHECK (rating IN ('up', 'down')),
    reason          TEXT,
    revision        INTEGER NOT NULL CHECK (revision >= 1),
    updated_at      TEXT NOT NULL,
    CHECK (rating = 'down' OR reason IS NULL)
) STRICT;

CREATE TABLE feedback_revision (
    trace_id   TEXT NOT NULL REFERENCES feedback (trace_id) ON DELETE CASCADE,
    revision   INTEGER NOT NULL,
    rating     TEXT NOT NULL,
    reason     TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (trace_id, revision)
) STRICT;

-- A bad answer that could become an evaluation case. Nothing here reaches the golden dataset.
CREATE TABLE candidate (
    trace_id    TEXT PRIMARY KEY REFERENCES feedback (trace_id) ON DELETE CASCADE,
    status      TEXT NOT NULL CHECK (status IN ('proposed', 'withdrawn', 'accepted', 'dismissed')),
    question    TEXT,  -- erased when withdrawn or dismissed
    proposed_at TEXT NOT NULL,
    decided_by  TEXT,
    decided_at  TEXT,
    CHECK ((question IS NOT NULL) = (status IN ('proposed', 'accepted'))),
    CHECK (status NOT IN ('accepted', 'dismissed')
           OR (decided_by IS NOT NULL AND decided_at IS NOT NULL))
) STRICT;

PRAGMA user_version = 1;

COMMIT;
