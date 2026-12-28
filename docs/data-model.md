# Data model and provenance

The schema is in [`schema.sql`](../backend/app/db/schema.sql). Provenance rules are database constraints, so an import script cannot bypass them.

| Table | Holds |
| --- | --- |
| `vehicle_model` | Candidate name and search year range |
| `vehicle_variant` | Exact generation, year, engine, transmission, trim and market |
| `evidence_source` | One capture of one source |
| `technical_specification` | A technical claim about one exact variant |
| `reviewer` | A person allowed to decide, with a hash of their access token |
| `specification_decision` | Log of every decision on a specification |
| `review_batch`, `review_batch_item` | Which decisions were confirmed together |
| `mapping_decision` | Log of every decision on the model year of a sheet's column |
| `market_listing` | An asking price observed on a date |
| `owner_review` | A subjective owner opinion |
| `golden_evaluation_case` | A human-approved evaluation case |
| `human_judgment` | One annotator's score for one criterion of one response |

`golden_case_evidence` and `golden_case_variant` link a case to its sources and vehicles.

## Provenance fields

| Requirement | Where |
| --- | --- |
| Source URL, local file name, capture date, source type, market | `evidence_source`. The URL may be empty only for a local file whose SHA-256 is recorded |
| Confidence and review status | The source and each record derived from it, because a reliable page can still be transcribed wrongly |
| Exact variant mapping | Required for specifications; `variant_match_status` for listings and reviews |
| Position in the source | `page_number`, `source_locator` and `source_excerpt` on specifications |
| Printed and normalized value | `original_text`, `original_unit`; `value_number` or `value_text`, `unit` |
| How and when it was extracted | `extraction_method`, `extracted_at`, `extraction_note` |
| Current decision | `review_status`, `reviewed_by`, `reviewed_at`, `review_reason` |
| Value not in the source | A row with `availability = 'missing'` and no value |

`review_status = 'unreviewed'` means pending human review.

Capturing a URL again on a later date creates a new `evidence_source` row. `content_sha256` can show whether its content changed.

## Enforced rules

1. A specification needs an exact variant and a source.
2. Owner and marketplace sources cannot support a specification.
3. Evidence from another market can be stored, but not marked `verified`.
4. Claims may disagree, between sources or between pages of one source, but only one value per variant and specification can be `verified`.
5. Verifying or rejecting a record requires a reviewer and a date.
6. A variant needs evidence before it can be verified or marked as officially sold (or not sold).
7. A missing field cannot be verified or rejected.
8. Listings and reviews may stay `unmatched`. If matched, the variant must belong to the same model.

For an owner review, `verified` means the opinion was captured faithfully. It does not mean the claim is technically true.

## Known limits

- The golden dataset lives in a JSON file. The `golden_*` tables are still empty and lack its newer fields, such as evidence roles and criteria.
- `measurement_condition` holds a condition printed by the source (public). `extraction_note` and `review_reason` are for reviewers (internal).
- Listing prices never count as technical evidence. See [observed adverts](assistant.md#observed-adverts) for how they are shown.
- Listing prices keep their original currency. No exchange rate is stored: the assistant converts only with a rate that the user writes in the question.
- Specification names (`spec_key`) are free text in the database. The importer uses the list in `app/ingestion/documents.py`.
- The database does not check that the source behind a verified specification was itself reviewed.
- Migrations are plain SQL files in `backend/app/db/migrations`, applied at startup. Version 2 and 3 databases are upgraded to version 4 with their records and decisions kept. Version 1 held only seed data and is refused.
