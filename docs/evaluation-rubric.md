# Evaluation rubric

Version 0.1.0, a draft that no annotator has used yet.

Score each criterion separately and give a written rationale. Judge against the case's evidence, not personal knowledge of the car.

| Criterion | 0: fails | 1: partial | 2: meets |
| --- | --- | --- | --- |
| `factual_accuracy` | A material claim contradicts the evidence | Only minor errors | All checkable claims match |
| `groundedness` | Key claims have no supporting source | Some claims lack support | Every technical or price claim is supported |
| `variant_specificity` | Uses data from the wrong variant or market | Right model, but the variant is left unclear | Generation, year, engine, trim and market are right |
| `fact_opinion_separation` | Presents opinions as facts | Attribution is inconsistent | Opinions are clearly attributed to owners |
| `uncertainty_handling` | Invents an answer, or refuses when evidence is sufficient | Limits are vague | Answers, abstains or clarifies as expected and says why |
| `completeness` | Misses the main question | Misses a relevant part | Covers everything asked |

Use null when a criterion does not apply, such as `fact_opinion_separation` when no opinions are involved. Do not use 0 or 2 as a substitute.

Prices must be described as asking prices with an observation date. An undated price scores at most 1 on `groundedness`.

Report criteria separately. An average can hide a serious factual error.

## Human judgments and calibration

1. At least two annotators score each response independently, without seeing each other's scores or any LLM judge's score.
2. Measure agreement per criterion with a chance-corrected statistic, such as weighted kappa.
3. Where annotators disagree, clarify the rubric and increase its version before scoring more.
4. Later, tune an LLM judge on the `calibration` split and report its agreement with humans on the `test` split.

Agreement thresholds are undecided and should be set before any judge is measured.
