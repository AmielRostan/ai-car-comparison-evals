# Judge measured on the development fixtures

`20261224T223814Z-development-qwen2.5-7b`. Fictional cars and planted flaws; see `data/judge_fixtures/`.

**The judge was written while looking at these answers, so this is optimistic.**

| Measure | Result |
| --- | --- |
| Valid scores | 79 of 79 (100%) |
| Valid scores equal to the expected one | 79 of 79 (100%) |
| Expected scores that it got right, counting missing ones as wrong | 79 of 79 (100%) |
| Answers with a planted flaw that no score shows | 0 of 15 (0%) |
| False alarms: a score below 2 where 2 was right | 0 of 61 (0%) |
| Confidence | 0 of 7 low-confidence scores were wrong, and 0 of 72 others (one-sided Fisher p = 1.00) |
| Calls | 93, median 0.9 s |

## By criterion

| Criterion | Expected scores | No valid score | Right | Too high | Too low |
| --- | --- | --- | --- | --- | --- |
| `factual_accuracy` | 20 | 0 | 20 | 0 | 0 |
| `groundedness` | 19 | 0 | 19 | 0 | 0 |
| `variant_specificity` | 20 | 0 | 20 | 0 | 0 |
| `uncertainty_handling` | 5 | 0 | 5 | 0 | 0 |
| `completeness` | 15 | 0 | 15 | 0 | 0 |

## By planted flaw

| Flaw | Answers | Lowered a score | Named as this kind |
| --- | --- | --- | --- |
| `wrong_value` | 2 | 2 | 2 |
| `wrong_vehicle` | 2 | 2 | 2 |
| `unsupported_claim` | 2 | 2 | 2 |
| `unsupported_citation` | 2 | 2 | 2 |
| `advice` | 1 | 1 | 1 |
| `omitted_conclusion` | 3 | 3 | 3 |
| `omitted_part` | 1 | 1 | 1 |
| `conflict_chosen` | 1 | 1 | 1 |
| `gap_overstated` | 1 | 1 | 1 |

## Mistakes of the judge

None.

## Setup

- **Judge:** qwen2.5:7b, digest `845dbda0ea48`, prompt 2.0.0, code `dd2bf192827d`
- **Fixtures:** `77c9f8d211ce`
- **Time:** 2026-12-24T22:38:14+00:00 to 2026-12-24T22:39:42+00:00
