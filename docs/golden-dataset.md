# Golden dataset guide

[`golden_dataset.json`](../data/golden/golden_dataset.json) is intentionally empty. Cases are added only when a person can support them with captured evidence. The test suite validates the file against [`golden.py`](../backend/app/schemas/golden.py). Nothing imports it into SQLite yet.

## Case fields

| Field | Meaning |
| --- | --- |
| `case_key` | Stable, unique identifier |
| `category` | Type of question, such as specification lookup or comparison |
| `split` | `calibration` for tuning a judge, `test` for held-out measurement |
| `language` | Language of the question, such as `es` |
| `question` | The user's question |
| `expected_behavior` | `answer`, `abstain` (evidence is missing) or `clarify` (the question is ambiguous) |
| `reference_answer` | Human-written answer, or the expected refusal or clarification |
| `variants` | Exact vehicles: `model_slug`, `generation`, `model_year`, `engine`, `trim`, `market_code` |
| `evidence_urls` | Sources supporting the reference answer |
| `status` | `draft`, `approved` or `retired` |
| `approved_by`, `approved_at` | Who approved the case and when |

## Adding a case

1. Capture and review the evidence.
2. Write the case as a `draft`. Leave `reference_answer` null if it is not supported yet.
3. Have a person check every claim against the evidence for that exact variant and market.
4. Set `approved`. Approved cases need a reference answer and an approver; `answer` cases also need evidence.
5. Increase `dataset_version` when approved cases change, so results remain comparable.

Do not use model output as ground truth, and do not tune prompts or judges on the `test` split.
