-- Adds the measurement condition that a source prints next to a value, such as 'without mirrors'.
-- Statuses, values, notes and decisions are not touched. Values that a person already decided on
-- keep NULL, because that person did not see the condition as part of the value.

BEGIN;

ALTER TABLE technical_specification ADD COLUMN measurement_condition TEXT
    CHECK (measurement_condition IS NULL OR (availability = 'documented'
           AND measurement_condition <> '' AND measurement_condition NOT GLOB '*[^a-z_]*'));

-- Only for sheets whose row label prints the condition, identified by the hash of the file.
WITH printed (content_sha256, spec_key, condition) AS (VALUES
    ('ea7ef32d5b51f6e1c4e5bd918e2cecf837e8600ecca13052745cdd3254ab6ca9', 'width', 'without_mirrors'),
    ('ea7ef32d5b51f6e1c4e5bd918e2cecf837e8600ecca13052745cdd3254ab6ca9', 'height', 'without_roof_rack'),
    ('ea7ef32d5b51f6e1c4e5bd918e2cecf837e8600ecca13052745cdd3254ab6ca9', 'luggage_capacity', 'third_row_folded'),
    ('5ecbea65a4a4199b7ff85dcb739cfb459a749fbe3ce69fdbc1489b8a5b17c3ab', 'width', 'without_mirrors'),
    ('5ecbea65a4a4199b7ff85dcb739cfb459a749fbe3ce69fdbc1489b8a5b17c3ab', 'height', 'without_roof_bars'),
    ('5ecbea65a4a4199b7ff85dcb739cfb459a749fbe3ce69fdbc1489b8a5b17c3ab', 'luggage_capacity', 'seats_up'),
    ('3fc681289bb26564d9612153212b2b717808e27b7fd4d6820a90dd0e1f59c876', 'width', 'without_mirrors'),
    ('3fc681289bb26564d9612153212b2b717808e27b7fd4d6820a90dd0e1f59c876', 'luggage_capacity', 'to_load_cover'),
    ('59db72bbf619caccdc159a9c3d065d04fbcf67339f763cf5d941b54c2f672816', 'width', 'without_mirrors')
)
UPDATE technical_specification SET measurement_condition = printed.condition
FROM printed JOIN evidence_source ON evidence_source.content_sha256 = printed.content_sha256
WHERE technical_specification.evidence_source_id = evidence_source.id
  AND technical_specification.spec_key = printed.spec_key
  AND technical_specification.availability = 'documented'
  AND technical_specification.review_status = 'unreviewed';

PRAGMA user_version = 5;

COMMIT;
