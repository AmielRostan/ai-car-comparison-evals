-- Adds the review workflow. Existing records and decisions are kept.
-- The table is rebuilt because SQLite cannot drop its old UNIQUE constraint.

BEGIN;

ALTER TABLE technical_specification RENAME TO technical_specification_v2;

CREATE TABLE technical_specification (
    id                   INTEGER PRIMARY KEY,
    vehicle_variant_id   INTEGER NOT NULL REFERENCES vehicle_variant (id),
    spec_key             TEXT NOT NULL CHECK (trim(spec_key) <> ''),
    -- 'missing' records that this source was read and does not give the value.
    availability         TEXT NOT NULL DEFAULT 'documented'
                         CHECK (availability IN ('documented', 'missing')),
    value_text           TEXT,  -- normalized
    value_number         REAL,  -- normalized
    unit                 TEXT,  -- normalized
    original_text        TEXT,  -- as printed in the source
    original_unit        TEXT,
    evidence_source_id   INTEGER NOT NULL,
    source_type          TEXT NOT NULL CHECK (source_type IN (
                             'manufacturer_document', 'manufacturer_website',
                             'government_record', 'press_review')),
    evidence_market_code TEXT NOT NULL,
    page_number          INTEGER CHECK (page_number > 0),
    source_locator       TEXT,  -- table, row or section
    source_excerpt       TEXT,
    extraction_method    TEXT CHECK (extraction_method IN ('pdf_text', 'image_transcription')),
    extracted_at         TEXT CHECK (extracted_at IS NULL OR datetime(extracted_at) IS NOT NULL),
    extraction_note      TEXT,  -- ambiguity or reason for a gap, for the reviewer
    confidence           TEXT CHECK (confidence IN ('low', 'medium', 'high')),
    review_status        TEXT NOT NULL DEFAULT 'unreviewed'
                         CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    reviewed_by          TEXT,
    reviewed_at          TEXT,
    review_reason        TEXT,
    FOREIGN KEY (evidence_source_id, source_type, evidence_market_code)
        REFERENCES evidence_source (id, source_type, market_code),
    -- A gap is not a fact, so there is nothing to verify or reject.
    CHECK (availability = 'documented' OR review_status = 'unreviewed'),
    CHECK (review_status <> 'unreviewed'
           OR (reviewed_by IS NULL AND reviewed_at IS NULL AND review_reason IS NULL)),
    CHECK ((availability = 'documented') = (value_text IS NOT NULL OR value_number IS NOT NULL)),
    CHECK (review_status = 'unreviewed' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
    -- Foreign-market evidence can be stored, but never verified for Argentina.
    CHECK (review_status <> 'verified' OR evidence_market_code = 'AR')
) STRICT;

INSERT INTO technical_specification (
    id, vehicle_variant_id, spec_key, availability, value_text, value_number, unit,
    original_text, original_unit, evidence_source_id, source_type, evidence_market_code,
    page_number, source_locator, source_excerpt, extraction_method, extracted_at,
    extraction_note, confidence, review_status, reviewed_by, reviewed_at)
SELECT
    id, vehicle_variant_id, spec_key, availability, value_text, value_number, unit,
    original_text, original_unit, evidence_source_id, source_type, evidence_market_code,
    page_number, source_locator, source_excerpt, extraction_method, extracted_at,
    extraction_note, confidence, review_status, reviewed_by, reviewed_at
FROM technical_specification_v2;

DROP TABLE technical_specification_v2;

-- One source can contradict itself on different pages, but makes one claim per page.
CREATE UNIQUE INDEX one_claim_per_source_page
    ON technical_specification (vehicle_variant_id, spec_key, evidence_source_id,
                                ifnull(page_number, 0));

-- Conflicting claims may coexist; only one can be the verified value.
CREATE UNIQUE INDEX one_verified_value_per_spec
    ON technical_specification (vehicle_variant_id, spec_key)
    WHERE review_status = 'verified' AND availability = 'documented';

-- People allowed to decide. Only a hash of the access token is stored.
CREATE TABLE reviewer (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE CHECK (trim(name) <> ''),
    token_sha256 TEXT NOT NULL UNIQUE CHECK (length(token_sha256) = 64)
) STRICT;

-- Every decision ever made. technical_specification holds only the current one.
CREATE TABLE specification_decision (
    id                         INTEGER PRIMARY KEY,
    technical_specification_id INTEGER NOT NULL REFERENCES technical_specification (id),
    decision                   TEXT NOT NULL
                               CHECK (decision IN ('verified', 'rejected', 'reopened')),
    reviewer_id                INTEGER NOT NULL REFERENCES reviewer (id),
    decided_at                 TEXT NOT NULL CHECK (datetime(decided_at) IS NOT NULL),
    reason                     TEXT,
    value_seen                 TEXT NOT NULL  -- the value the reviewer decided on
) STRICT;

PRAGMA user_version = 3;

COMMIT;
