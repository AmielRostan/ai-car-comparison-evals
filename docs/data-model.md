# Data model and provenance

The schema is in [`schema.sql`](../backend/app/db/schema.sql). Provenance rules are database constraints, so a future import script cannot bypass them.

| Table | Holds |
| --- | --- |
| `vehicle_model` | Candidate name and search year range |
| `vehicle_variant` | Exact generation, year, engine, trim and market |
| `evidence_source` | One capture of one source |
| `technical_specification` | A technical claim about one exact variant |
| `market_listing` | An asking price observed on a date |
| `owner_review` | A subjective owner opinion |
| `golden_evaluation_case` | A human-approved evaluation case |
| `human_judgment` | One annotator's score for one criterion of one response |

`golden_case_evidence` and `golden_case_variant` link a case to its sources and vehicles.

## Provenance fields

| Requirement | Where |
| --- | --- |
| Source URL, capture date, source type, market | `evidence_source` |
| Confidence and review status | The source and each record derived from it, because a reliable page can still be transcribed wrongly |
| Exact variant mapping | Required for specifications; `variant_match_status` for listings and reviews |
| Position in the source | `source_locator` and `source_excerpt` on specifications |

Capturing a URL again on a later date creates a new `evidence_source` row. `content_sha256` can show whether its content changed.

## Enforced rules

1. A specification needs an exact variant and a source.
2. Owner and marketplace sources cannot support a specification.
3. Evidence from another market can be stored, but not marked `verified`.
4. Sources may disagree, but only one value per variant and specification can be `verified`.
5. Verifying or rejecting a record requires a reviewer and a date.
6. A variant needs evidence before it can be verified or marked as officially sold (or not sold).
7. Listings and reviews may stay `unmatched`. If matched, the variant must belong to the same model.

For an owner review, `verified` means the opinion was captured faithfully. It does not mean the claim is technically true.

## Known limits

- Listing prices keep their original currency. ARS conversion needs a dated exchange-rate source, which is not modelled yet.
- Specification names (`spec_key`) are free text until a controlled vocabulary is agreed.
- The database does not check that the source behind a verified specification was itself reviewed.
- There is no migration tool. `PRAGMA user_version` detects a mismatched database and the app refuses to start.
