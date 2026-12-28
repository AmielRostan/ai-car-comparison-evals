-- Schema version 4. Rationale: docs/data-model.md
--
-- Shared conventions
--   market_code    ISO 3166-1 alpha-2; 'ZZ' = unknown or not market-specific.
--   review_status  unreviewed | verified | rejected (a human decision).
--                  'unreviewed' means pending human review.
--   confidence     low | medium | high; NULL until someone assesses it.
--   dates          ISO 8601 text.

BEGIN;

CREATE TABLE vehicle_model (
    id                  INTEGER PRIMARY KEY,
    slug                TEXT NOT NULL UNIQUE,
    make                TEXT NOT NULL,
    name                TEXT NOT NULL,
    -- Search scope requested for the project, not verified production years.
    candidate_year_from INTEGER NOT NULL,
    candidate_year_to   INTEGER,  -- NULL = open-ended
    review_status       TEXT NOT NULL DEFAULT 'unreviewed'
                        CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    UNIQUE (make, name),
    CHECK (candidate_year_to IS NULL OR candidate_year_to >= candidate_year_from)
) STRICT;

CREATE TABLE evidence_source (
    id             INTEGER PRIMARY KEY,
    source_type    TEXT NOT NULL CHECK (source_type IN (
                       'manufacturer_document', 'manufacturer_website', 'government_record',
                       'press_review', 'marketplace_listing', 'owner_forum', 'owner_review_site')),
    url            TEXT CHECK (url LIKE 'http://%' OR url LIKE 'https://%'),
    file_name      TEXT,  -- local copy, for documents kept in data/raw
    title          TEXT,
    publisher      TEXT,
    market_code    TEXT NOT NULL CHECK (length(market_code) = 2),
    published_at   TEXT CHECK (published_at IS NULL OR date(published_at) IS NOT NULL),
    captured_at    TEXT NOT NULL CHECK (date(captured_at) IS NOT NULL),
    content_sha256 TEXT CHECK (content_sha256 IS NULL OR length(content_sha256) = 64),
    confidence     TEXT CHECK (confidence IN ('low', 'medium', 'high')),
    review_status  TEXT NOT NULL DEFAULT 'unreviewed'
                   CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    reviewed_by    TEXT,
    reviewed_at    TEXT,
    notes          TEXT,
    UNIQUE (url, captured_at),
    -- A local file may have no recorded URL, but then its content must be pinned.
    CHECK (url IS NOT NULL OR (file_name IS NOT NULL AND content_sha256 IS NOT NULL)),
    -- Targets for the composite foreign keys below.
    UNIQUE (id, source_type),
    UNIQUE (id, source_type, market_code),
    CHECK (review_status = 'unreviewed' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
) STRICT;

-- One local file is one source, however often it is imported.
CREATE UNIQUE INDEX one_source_per_file
    ON evidence_source (content_sha256)
    WHERE file_name IS NOT NULL;

-- One row per exact generation + year + engine + transmission + trim + market.
CREATE TABLE vehicle_variant (
    id                 INTEGER PRIMARY KEY,
    vehicle_model_id   INTEGER NOT NULL REFERENCES vehicle_model (id),
    generation         TEXT NOT NULL CHECK (trim(generation) <> ''),
    model_year         INTEGER NOT NULL,
    engine             TEXT NOT NULL CHECK (trim(engine) <> ''),
    transmission       TEXT NOT NULL CHECK (trim(transmission) <> ''),
    trim_name          TEXT NOT NULL CHECK (trim(trim_name) <> ''),
    market_code        TEXT NOT NULL DEFAULT 'AR' CHECK (market_code = 'AR'),
    officially_sold    TEXT NOT NULL DEFAULT 'unknown'
                       CHECK (officially_sold IN ('unknown', 'yes', 'no')),
    evidence_source_id INTEGER REFERENCES evidence_source (id),
    confidence         TEXT CHECK (confidence IN ('low', 'medium', 'high')),
    review_status      TEXT NOT NULL DEFAULT 'unreviewed'
                       CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    reviewed_by        TEXT,
    reviewed_at        TEXT,
    UNIQUE (vehicle_model_id, generation, model_year, engine, transmission, trim_name,
            market_code),
    UNIQUE (id, vehicle_model_id),
    CHECK (review_status = 'unreviewed' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
    CHECK (evidence_source_id IS NOT NULL
           OR (review_status <> 'verified' AND officially_sold = 'unknown'))
) STRICT;

-- Technical claims. Owner and marketplace sources are rejected by source_type.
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
    -- A code for the condition that the source itself prints next to the value. Public: it is shown
    -- with the value. NULL = none printed. Notes and reasons are internal and never go here.
    measurement_condition TEXT
    CHECK (measurement_condition IS NULL OR (availability = 'documented'
           AND measurement_condition <> '' AND measurement_condition NOT GLOB '*[^a-z_]*')),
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

-- Asking prices observed at a point in time, never vehicle attributes.
CREATE TABLE market_listing (
    id                   INTEGER PRIMARY KEY,
    vehicle_model_id     INTEGER NOT NULL REFERENCES vehicle_model (id),
    vehicle_variant_id   INTEGER,
    variant_match_status TEXT NOT NULL DEFAULT 'unmatched'
                         CHECK (variant_match_status IN ('unmatched', 'probable', 'exact')),
    evidence_source_id   INTEGER NOT NULL,
    source_type          TEXT NOT NULL DEFAULT 'marketplace_listing'
                         CHECK (source_type = 'marketplace_listing'),
    market_code          TEXT NOT NULL DEFAULT 'AR' CHECK (market_code = 'AR'),
    advertised_title     TEXT NOT NULL,
    advertised_year      INTEGER,
    asking_price         INTEGER NOT NULL CHECK (asking_price > 0),  -- whole currency units
    currency             TEXT NOT NULL CHECK (currency IN ('USD', 'ARS')),
    odometer_km          INTEGER CHECK (odometer_km >= 0),
    location             TEXT,
    observed_at          TEXT NOT NULL CHECK (date(observed_at) IS NOT NULL),
    confidence           TEXT CHECK (confidence IN ('low', 'medium', 'high')),
    review_status        TEXT NOT NULL DEFAULT 'unreviewed'
                         CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    reviewed_by          TEXT,
    reviewed_at          TEXT,
    FOREIGN KEY (evidence_source_id, source_type, market_code)
        REFERENCES evidence_source (id, source_type, market_code),
    FOREIGN KEY (vehicle_variant_id, vehicle_model_id)
        REFERENCES vehicle_variant (id, vehicle_model_id),
    CHECK ((variant_match_status = 'unmatched') = (vehicle_variant_id IS NULL)),
    CHECK (review_status = 'unreviewed' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
) STRICT;

-- Subjective opinions. 'verified' means faithfully captured, not technically true.
CREATE TABLE owner_review (
    id                   INTEGER PRIMARY KEY,
    vehicle_model_id     INTEGER NOT NULL REFERENCES vehicle_model (id),
    vehicle_variant_id   INTEGER,
    variant_match_status TEXT NOT NULL DEFAULT 'unmatched'
                         CHECK (variant_match_status IN ('unmatched', 'probable', 'exact')),
    evidence_source_id   INTEGER NOT NULL,
    source_type          TEXT NOT NULL
                         CHECK (source_type IN ('owner_forum', 'owner_review_site')),
    opinion_text         TEXT NOT NULL CHECK (trim(opinion_text) <> ''),
    language             TEXT NOT NULL DEFAULT 'es',
    topic                TEXT,
    ownership_months     INTEGER CHECK (ownership_months >= 0),
    odometer_km          INTEGER CHECK (odometer_km >= 0),
    confidence           TEXT CHECK (confidence IN ('low', 'medium', 'high')),
    review_status        TEXT NOT NULL DEFAULT 'unreviewed'
                         CHECK (review_status IN ('unreviewed', 'verified', 'rejected')),
    reviewed_by          TEXT,
    reviewed_at          TEXT,
    FOREIGN KEY (evidence_source_id, source_type)
        REFERENCES evidence_source (id, source_type),
    FOREIGN KEY (vehicle_variant_id, vehicle_model_id)
        REFERENCES vehicle_variant (id, vehicle_model_id),
    CHECK ((variant_match_status = 'unmatched') = (vehicle_variant_id IS NULL)),
    CHECK (review_status = 'unreviewed' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
) STRICT;

CREATE TABLE golden_evaluation_case (
    id                INTEGER PRIMARY KEY,
    case_key          TEXT NOT NULL,
    dataset_version   TEXT NOT NULL,
    category          TEXT NOT NULL,
    split             TEXT NOT NULL CHECK (split IN ('calibration', 'test')),
    language          TEXT NOT NULL,
    question          TEXT NOT NULL CHECK (trim(question) <> ''),
    expected_behavior TEXT NOT NULL CHECK (expected_behavior IN ('answer', 'abstain', 'clarify')),
    reference_answer  TEXT,
    status            TEXT NOT NULL DEFAULT 'draft'
                      CHECK (status IN ('draft', 'approved', 'retired')),
    approved_by       TEXT,
    approved_at       TEXT,
    UNIQUE (dataset_version, case_key),
    CHECK (status <> 'approved' OR (reference_answer IS NOT NULL
           AND approved_by IS NOT NULL AND approved_at IS NOT NULL))
) STRICT;

CREATE TABLE golden_case_evidence (
    golden_case_id     INTEGER NOT NULL REFERENCES golden_evaluation_case (id) ON DELETE CASCADE,
    evidence_source_id INTEGER NOT NULL REFERENCES evidence_source (id),
    PRIMARY KEY (golden_case_id, evidence_source_id)
) STRICT;

CREATE TABLE golden_case_variant (
    golden_case_id     INTEGER NOT NULL REFERENCES golden_evaluation_case (id) ON DELETE CASCADE,
    vehicle_variant_id INTEGER NOT NULL REFERENCES vehicle_variant (id),
    PRIMARY KEY (golden_case_id, vehicle_variant_id)
) STRICT;

-- One human score per response, criterion and annotator; the later calibration target.
CREATE TABLE human_judgment (
    id             INTEGER PRIMARY KEY,
    golden_case_id INTEGER NOT NULL REFERENCES golden_evaluation_case (id),
    response_key   TEXT NOT NULL,  -- stable id of the response being judged
    response_text  TEXT NOT NULL,
    rubric_version TEXT NOT NULL,
    criterion      TEXT NOT NULL,
    score          INTEGER CHECK (score BETWEEN 0 AND 2),  -- NULL = not applicable
    rationale      TEXT NOT NULL CHECK (trim(rationale) <> ''),
    annotator      TEXT NOT NULL,
    judged_at      TEXT NOT NULL CHECK (date(judged_at) IS NOT NULL),
    UNIQUE (golden_case_id, response_key, rubric_version, criterion, annotator)
) STRICT;

PRAGMA user_version = 5;

COMMIT;
