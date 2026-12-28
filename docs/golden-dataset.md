# Golden dataset guide

[`golden_dataset.json`](../data/golden/golden_dataset.json) holds evaluation cases in Spanish. Its format is defined in [`golden.py`](../backend/app/schemas/golden.py).

The current questions and answers were **drafted by an AI assistant** from human-verified claims. A draft is not ground truth. Use only `approved` cases for evaluation.

## Commands

Run from `backend/`, with the virtual environment active.

| Command | Effect |
| --- | --- |
| `python -m app.golden validate` | Checks every case against the database. Writes nothing; exits with 1 if there are problems |
| `python -m app.golden report` | Writes [the review report](../data/reports/golden_review.md) |
| `python -m app.golden approve GC-001` | Approves one draft |
| `python -m app.golden reopen GC-001` | Returns a case to draft |
| `python -m app.golden retire GC-001` | Takes a draft out of use but keeps it in the file |

The last three ask for your reviewer token, change one case and refresh the report.

## Reviewing a case

1. Run `report` and open the report.
2. Read the question, the reference answer and the evidence table. Open the page links to check the source.
3. Check what the validator cannot: that each value belongs to the right trim, that comparisons are right, and that the expected behavior is what you want.
4. If something is wrong, edit the case in `golden_dataset.json`, then run `validate` and `report`.
5. Approve the case, or retire it if it is not useful.

Approval stores your name, the time and a hash of the content. If the case is edited later, or its evidence is reopened, `validate` fails until the case is fixed and approved again.

## Case fields

| Field | Meaning |
| --- | --- |
| `case_key` | Stable, unique identifier. Do not give one to a different case after it has been approved |
| `category` | `specification_lookup`, `variant_comparison`, `multi_fact`, `missing_evidence`, `contradictory_sources` or `wrong_variant_trap` |
| `split` | `calibration` for tuning, `test` for held-out measurement |
| `language`, `question` | The user's question and its language |
| `expected_behavior` | `answer`, `abstain` (evidence is missing or contradictory) or `clarify` (the question cannot be answered usefully without more information). If the evidence covers every trim, use `answer` and list them all. No current case uses `clarify` |
| `reference_answer` | A model answer, refusal or clarification |
| `variants` | Exact vehicles: `model_slug`, `generation`, `model_year`, `engine`, `transmission`, `trim`, `market_code` |
| `evidence` | Cited claims: `role`, `model_slug`, `trim`, `spec_key`, `value`, `source_url`, `page_number`, and `scope`: `model` if the source names no trim, otherwise `trim` |
| `evidence_urls` | The distinct sources in `evidence` |
| `differences` | Subtractions used in the answer |
| `criteria` | [Rubric](evaluation-rubric.md) criteria that apply, and what each means for this case |
| `purpose` | What the case tests |
| `drafted_by` | Who wrote the draft |
| `revisions` | Only in cases changed after approval: when, by whom, why, and the approval that ended. The hash finds the earlier text in the `golden_snapshot.json` of a run or in `data/golden/history` |
| `status` | `draft`, `approved` or `retired` |
| `approved_by`, `approved_at`, `approved_content_sha256` | Set by `approve` |

## Evidence roles

| Role | Requirement |
| --- | --- |
| `fact` | The claim is `verified`, and no other live claim contradicts it |
| `disputed` | The claim is pending and contradicted. `evidence` must list every competing value, so that a leak can be detected. The answer must call the contradiction "sin resolver" and must not contain any of the values |
| `missing` | The source was read and does not give the field |

Validation also requires fixed phrases in the reference answer:

- The measurement condition of a cited fact, such as "sin espejos", if its source prints one.
- "no distingue versiones" when a cited fact has `scope: model`, as with everything read from the Taos energy label.
- "en nuestro sistema" in every `abstain` case, so that it describes our evidence and not what can be known.

An `answer` case may cite only facts. If you settle a contradiction on the review screen, the cases that cite it stop validating, because their expected answer has changed. A `contradictory_sources` case may then cite the verified value as a `fact`, as long as a different value of the same field was rejected. It must not say "sin resolver".

## What validation cannot check

It confirms that cited claims exist, that the answer includes them, and that the answer contains no unsupported number. It does not understand sentences, so it would not notice two trims' values being swapped. That is why each case needs a person.

New non-numeric values need their Spanish wording added to `SPANISH_WORDING` in `backend/app/wording.py`, which the assistant also uses.

## Splits

Do not tune prompts, judges or the assistant on the `test` split. Validation refuses a dataset in which a field of a model, such as Tiguan Allspace power, is cited in both splits, even for different trims.

Two limits remain:

- Both splits use the same two documents and similar question types. Treat results as a check of behavior, not as a measure of performance on unseen vehicles.
- Only one contradiction is documented, the Taos displacement, and a person has settled it. It is used in calibration (GC-015), so the test split has no contradiction case, and no case covers an open contradiction.

**GC-015 has been revised twice.** Each approval belongs only to its own text.

| Dataset | Expected answer | Why it changed |
| --- | --- | --- |
| 0.3.0 | Both values, unverified | |
| 0.4.0 | Abstain without quoting either value | The assistant [no longer quotes](assistant.md#evidence-policy) unverified values |
| 0.5.0 | 1.395 cm³, from page 3, for the model | On 28 December 2026 a person verified 1395 cm³ and rejected 1398 cm³ for the three trims |

The PDF still prints both figures. What is settled is the review, not the document. While a revised case is a draft, evaluations skip it, so results of different versions are not directly comparable.

`data/golden/history` keeps the dataset and the rubric of a version that no run has saved. Do not edit those files.

Increase `dataset_version` when approved cases change, so results remain comparable.
