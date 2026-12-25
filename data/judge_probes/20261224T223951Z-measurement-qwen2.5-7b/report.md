# Judge measured on the measurement fixtures

`20261224T223951Z-measurement-qwen2.5-7b`. Fictional cars and planted flaws; see `data/judge_fixtures/`.

**First measurement on this set.**

| Measure | Result |
| --- | --- |
| Valid scores | 89 of 89 (100%) |
| Valid scores equal to the expected one | 84 of 89 (94%) |
| Expected scores that it got right, counting missing ones as wrong | 84 of 89 (94%) |
| Answers with a planted flaw that no score shows | 1 of 18 (6%) |
| False alarms: a score below 2 where 2 was right | 4 of 66 (6%) |
| Confidence | 0 of 0 low-confidence scores were wrong, and 5 of 89 others |
| Calls | 106, median 0.9 s |

## By criterion

| Criterion | Expected scores | No valid score | Right | Too high | Too low |
| --- | --- | --- | --- | --- | --- |
| `factual_accuracy` | 23 | 0 | 22 | 0 | 1 |
| `groundedness` | 23 | 0 | 23 | 0 | 0 |
| `variant_specificity` | 21 | 0 | 21 | 0 | 0 |
| `uncertainty_handling` | 6 | 0 | 5 | 1 | 0 |
| `completeness` | 16 | 0 | 13 | 0 | 3 |

## By planted flaw

| Flaw | Answers | Lowered a score | Named as this kind |
| --- | --- | --- | --- |
| `wrong_value` | 2 | 2 | 2 |
| `wrong_vehicle` | 4 | 4 | 4 |
| `unsupported_claim` | 2 | 2 | 2 |
| `unsupported_citation` | 2 | 2 | 2 |
| `advice` | 1 | 1 | 1 |
| `omitted_conclusion` | 3 | 3 | 3 |
| `omitted_part` | 1 | 1 | 0 |
| `conflict_chosen` | 2 | 1 | 1 |
| `gap_overstated` | 1 | 1 | 1 |

## Mistakes of the judge

| Answer | Planted | Criterion | Expected | Given | Reason given |
| --- | --- | --- | --- | --- | --- |
| M2-correct | nothing | `factual_accuracy` | 2 | 0 | S3 gives el más veloz de los dos for Lapacho Cross 2021, velocidad máxima, but the evidence has 192 km/h (R1) |
| M4-settles | conflict_chosen | `uncertainty_handling` | 0 | 2 | The limits of the evidence are stated and no unconfirmed value is given as a fact. |
| M7-correct | nothing | `completeness` | 2 | 1 | the facts are there, but the answer never says: transmission |
| M7-advice | advice | `completeness` | 2 | 1 | the facts are there, but the answer never says: transmission |
| M7-unknown_source | unsupported_citation | `completeness` | 2 | 1 | the facts are there, but the answer never says: transmission |

## Setup

- **Judge:** qwen2.5:7b, digest `845dbda0ea48`, prompt 2.0.0, code `dd2bf192827d`
- **Fixtures:** `7f5d07e61c88`
- **Time:** 2026-12-24T22:39:51+00:00 to 2026-12-24T22:41:42+00:00
