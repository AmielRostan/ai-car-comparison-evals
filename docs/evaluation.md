# Evaluation

`python -m app.evaluation` asks the assistant every approved [golden case](golden-dataset.md), checks the answers with fixed rules, and can score them with an [LLM judge](llm-judge.md). People can also score them with the [rubric](evaluation-rubric.md). That is optional and serves to audit the judge.

## Commands

Run from `backend/`, with the virtual environment active.

| Command | Effect |
| --- | --- |
| `python -m app.evaluation full` | Does everything: runs the approved calibration cases, judges the answers and writes both reports |
| `python -m app.evaluation run` | Only runs the approved calibration cases |
| `python -m app.evaluation run --case GC-001` | Runs only this case. Repeat `--case` for more |
| `python -m app.evaluation run --split test` | Runs the approved held-out cases |
| `python -m app.evaluation judge --run RUN` | Judges the saved answers of a run. See [LLM judge](llm-judge.md) |
| `python -m app.evaluation judge-report --run RUN` | Rebuilds the latest judge report, for example after human scoring |
| `python -m app.evaluation queue --run RUN` | Shows what a person has to decide. Changes nothing |
| `python -m app.evaluation probe` | Measures the judge on answers with planted flaws |
| `python -m app.evaluation report [RUN]` | Rebuilds `report.md` from `run.json` |
| `python -m app.evaluation review [RUN]` | Scores the final answers. Asks for your reviewer token |
| `python -m app.evaluation review [RUN] --target model` | Scores only the sentences the model wrote |
| `python -m app.evaluation review [RUN] --redo GC-001` | Scores one case again from the start |
| `python -m app.evaluation edit [RUN] --case GC-001 --reviewer NAME` | Corrects some of your scores for one case |
| `python -m app.evaluation scores [RUN]` | Writes `human_review.md` from everyone's scores |

`RUN` is a folder name and defaults to the latest run. `--out` and `--db`, placed before the command, change where runs are saved and which database is read. The [assistant's settings](assistant.md#settings) also apply here.

Exit codes for `run`, `judge` and `full`: 0 if it finished, whatever the results were; 1 if it could not start or stopped with an error; 3 if it was saved but some cases failed to run or some scores are missing.

## What a run guarantees

- Only `approved` cases run. If one was edited after approval, or its evidence changed, the run stops.
- The assistant receives the question and nothing else. All answers exist before grading starts.
- The assistant is used as it is. A wrapper records what the model wrote without changing it.
- The database and the dataset are only read. The run uses a temporary copy of the evidence.
- One split per run. **Keep `--split test` for the end**: once you change the assistant because of its results, it is no longer held out.

## Files

Each run has a folder, `data/evaluations/<time>-<split>/`, which later runs never overwrite.

| File | Content |
| --- | --- |
| `run.json` | Setup, answers, model replies, refused sentences, checks and metrics. `format_version` identifies its format |
| `report.md` | The same for reading |
| `golden_snapshot.json`, `rubric_snapshot.md` | The exact cases and rubric used |
| `reviews/reviewer-<id>.json` | One person's first scores, without reference answers |
| `reviews/reviewer-<id>.revisions.jsonl` | Their later corrections, one per line |
| `human_review.md` | Everyone's latest scores, and the list of corrections |

To compare runs, look at the hashes under the report's title. A difference in "Assistant code", "Model", "Evidence" or "Dataset" tells you what changed, and equal "All answers" hashes mean identical answers. If "evaluator" differs, the checks themselves changed, so do not compare their results.

## Model, server and final answer

Much of an answer is written by fixed code: comparisons, gaps, disputes, and any fact the model left out or got wrong. Results are therefore given for three texts:

| Text | Question it answers |
| --- | --- |
| Model, first reply | How good is the model on its own? This is before the assistant's checks |
| Model, sentences shown | What did the model contribute to the answer? Already filtered, so it flatters the model |
| Final answer | What did the user get? |

The report also says who gave each required piece of evidence. The model is judged only on facts, because it is never told about gaps or disputes and is instructed not to compare.

## Automatic checks

| Check | Fails if |
| --- | --- |
| Valid citations | A cited page has no evidence in the database, was not retrieved, or is missing from the list of sources; or a value has no citation |
| Right vehicle and source | A value belongs to another vehicle, dimension or page, or the limit "no distingue versiones" or a printed measurement condition is missing |
| No unsupported values | A number, gearbox, fuel or drivetrain is not in the evidence, an unverified value is revealed, even if it is labelled as unverified, or a verified value is called unresolved or unverified. Correct subtractions are allowed |
| Required evidence given | Any fact, gap, dispute or difference in the golden case is absent |
| Answered or abstained as expected | It gives a value for a missing or disputed field, declines although there is evidence, or does neither |

They compare against the database and the golden case, not against what the assistant retrieved.

## Human scoring

Optional. Score the cases in the [review queue](llm-judge.md#review-queue), or a sample.

1. To measure the judge fairly, score **before** opening `report.md`, `human_review.md` or a judge report, so that they do not influence you. The scoring screen shows no automatic results and no scores from other people.
2. For each criterion of the case, type 0, 1, 2 or `n` (does not apply), and a reason.
3. Type `q` to stop. Finished cases are saved, and the command continues from there next time.

Each score is tied to the exact response by a hash. The rubric asks for at least two people per response. Agreement between them is not calculated yet.

### Correcting a score

`edit` shows the response, your current scores and any earlier corrections, then goes through the criteria. Press Enter to keep a score, or type a new one and its reason. At the end it shows the changes, asks why you are correcting them, and saves only if you confirm. Add `--criterion factual_accuracy` (repeatable) to go straight to one criterion.

- You can edit only your own scores: `--reviewer` must be the owner of the token.
- The first scores are never changed. Each correction, including those made with `review --redo`, adds a line with the time, the reason, and the old and new values.
- Reports count only the latest scores. `human_review.md` is refreshed after an edit if it already exists.
- Do not edit the files in `reviews/` by hand. Each correction must follow from the scores before it, so most manual changes make the commands stop with an error. This catches mistakes, but it is not a protection against someone who rewrites the whole history.

## Limits

- The checks read Spanish with the same vocabulary as the assistant. A phrase that vocabulary cannot read is missed by both.
- They verify values, not conclusions. An answer that lists every fact but never says which version meets the condition can pass. So can one that names the wrong winner. The judge and human scores cover this.
- `clarify` cases get no automatic verdict on behavior.
- "Required evidence given" is strict: it expects everything the golden case cites, even if a shorter answer would do.
- There are few cases, all from two documents. Read the individual cases, not the percentages.
- The first case may include the time to load the model.
- Runs repeat closely because the model uses temperature 0 and a fixed seed, but another Ollama version or GPU can change the wording.
