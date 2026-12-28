-- Adds the decisions on source mappings and the batches of verifications.
-- Only new tables: existing records and decisions are not touched.

BEGIN;

-- Every decision on which model year a column of a sheet describes. The latest one stands.
CREATE TABLE mapping_decision (
    id             INTEGER PRIMARY KEY,
    content_sha256 TEXT NOT NULL CHECK (length(content_sha256) = 64),  -- the sheet
    trim_name      TEXT NOT NULL CHECK (trim(trim_name) <> ''),
    model_slug     TEXT NOT NULL REFERENCES vehicle_model (slug),
    model_year     INTEGER NOT NULL,
    decision       TEXT NOT NULL CHECK (decision IN ('approved', 'rejected', 'reversed')),
    reviewer_id    INTEGER NOT NULL REFERENCES reviewer (id),
    decided_at     TEXT NOT NULL CHECK (datetime(decided_at) IS NOT NULL),
    reason         TEXT,
    basis          TEXT NOT NULL CHECK (json_valid(basis)),  -- the evidence as it was shown
    effect         TEXT NOT NULL CHECK (json_valid(effect))  -- what changed in the claims
) STRICT;

-- One confirmed group of verifications. Each value still has its own decision record.
CREATE TABLE review_batch (
    id             INTEGER PRIMARY KEY,
    batch_key      TEXT NOT NULL UNIQUE,  -- chosen by the client, so a repeat does nothing
    request_sha256 TEXT NOT NULL CHECK (length(request_sha256) = 64),
    reviewer_id    INTEGER NOT NULL REFERENCES reviewer (id),
    decided_at     TEXT NOT NULL CHECK (datetime(decided_at) IS NOT NULL)
) STRICT;

CREATE TABLE review_batch_item (
    specification_decision_id INTEGER PRIMARY KEY REFERENCES specification_decision (id),
    review_batch_id           INTEGER NOT NULL REFERENCES review_batch (id)
) STRICT;

PRAGMA user_version = 4;

COMMIT;
