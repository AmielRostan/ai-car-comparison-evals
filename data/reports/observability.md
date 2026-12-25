# Assistant observability

Traces from 2026-12-25T14:42:29.824+00:00 to 2026-12-25T14:42:29.824+00:00.

## Traces

| Workflow | ok | error | rejected |
| --- | --- | --- | --- |
| chat | 1 | 0 | 0 |

Errors and rejections:

None.

## Latency

Workflows count successful traces only; steps count all. Percentiles are measured values (nearest rank), so with few traces p95 is close to the maximum.

| Workflow | Count | p50 ms | p95 ms | Max ms |
| --- | --- | --- | --- | --- |
| chat | 1 | 12,459 | 12,459 | 12,459 |

| Step | Count | p50 ms | p95 ms | Max ms |
| --- | --- | --- | --- | --- |
| answer_generation | 1 | 12,454 | 12,454 | 12,454 |
| llm_generation | 1 | 12,450 | 12,450 | 12,450 |
| output_validation | 1 | 4.0 | 4.0 | 4.0 |
| evidence_retrieval | 1 | 3.1 | 3.1 | 3.1 |
| input_guardrails | 1 | 0.1 | 0.1 | 0.1 |
| content_guardrails | 1 | 0.0 | 0.0 | 0.0 |

## Answers

- Fallback, no sentence of the model was accepted: 0 of 1 (0%)
- Completed by the server: 0 of 1 (0%)
- Needed a second attempt: 0 of 1 (0%)

Shares are of the answers for which the model was called.

| Mode | Count |
| --- | --- |
| model | 1 |

## Guardrail decisions

| Step | Category | Action | Reason | Count |
| --- | --- | --- | --- | --- |
| input_guardrails | none | allow | no_rule_matched | 1 |
| answer_generation | none | allow | all_checks_passed | 1 |

## Model usage

| Role | Model | Calls | Without token counts | Prompt tokens | Generated tokens | Inference p50 / p95 ms | Tokens per second | Cost |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| assistant | qwen2.5:7b | 1 | 0 | 484 | 78 | 12,424 / 12,424 | 46.2 | 0 USD (local, no API bill) |

Local inference has no API bill. Hardware and electricity are not included, so 0 does not mean free.

## Feedback

- Good: 0
- Bad: 0
- Corrected at least once: 0

None.

Proposed evaluation cases:

None.
