# LLM judge

A second model scores the assistant's saved answers with the [rubric](evaluation-rubric.md), so that a person does not have to score everything. It is not an oracle. Use it to find what to check, together with the [automatic checks](evaluation.md#automatic-checks), which use no LLM.

## Commands

Run from `backend/`, with the virtual environment active and Ollama running.

| Command | Effect |
| --- | --- |
| `python -m app.evaluation full` | Runs the approved calibration cases, judges them and writes both reports |
| `python -m app.evaluation judge --run RUN` | Judges a saved run without asking the assistant again. `RUN` defaults to the latest |
| `... judge --case GC-009` | Judges only this case. Repeat `--case` for more |
| `... judge --target draft` | Judges the model's first reply instead of the final answer |
| `... judge --no-reuse` | Asks again even if nothing changed |
| `python -m app.evaluation judge-report --run RUN` | Rebuilds the latest report without calling the judge, for example after human scoring |
| `python -m app.evaluation queue --run RUN` | Prints the summary and what a person has to decide. Changes nothing |
| `... queue --summary` | Only the summary |
| `... queue --case GC-009 --reason unsupported_claim` | Only this case or reason. Both can be repeated |
| `... queue --judgment NAME` | An earlier judgment, by folder name. Also works with `judge-report` |
| `python -m app.evaluation probe` | Measures the judge on the development fixtures |
| `python -m app.evaluation probe --set measurement --final` | Measures a finished judge. See [Measuring the judge](#measuring-the-judge) |

`judge` refuses held-out runs unless you add `--held-out`. Do not change prompts, models or rules because of what a held-out report says.

| Variable | Default |
| --- | --- |
| `CAR_JUDGE_MODEL` | `qwen2.5:7b` |
| `CAR_JUDGE_URL` | The assistant's `CAR_OLLAMA_URL` |
| `CAR_JUDGE_TIMEOUT` | `120` seconds per call |

Nothing is downloaded automatically. To compare judges, repeat the command with another model:

```bash
CAR_JUDGE_MODEL=mistral:latest python -m app.evaluation judge
```

The default is the assistant's own model, so it may favor its own style, and the command and the report warn about it. It was better than `mistral:latest` at finding planted errors with an earlier version of the prompt; the current version has only been measured with `qwen2.5:7b`. A stronger model from another family would be a better judge: install one and set `CAR_JUDGE_MODEL`.

## Final answer or model

| `--target` | Text that is judged |
| --- | --- |
| `final` (default) | Everything the user saw. Good scores here are partly the work of fixed server code |
| `model` | The model's sentences that reached the user. The assistant already removed the bad ones |
| `draft` | The model's first reply, before any check. This is the raw LLM |

In a judgment of the final answer, "Written by" says whether the quoted sentence came from the model or the server.

## How a score is made

The model reads, and the code compares and scores. The model never writes a score, so a score cannot contradict its reasons.

1. **Reading.** For each sentence the model lists its claims: vehicle, field, value, and whether the sentence gives it, denies it, compares, says that it is unknown or gives an opinion. It does not see the evidence, so it cannot adapt the reading to it.
2. **Comparing.** The code looks up that vehicle and field and compares figures and citations. The model is asked again only if the wording decides, such as "naftero" for "nafta", or which car wins.
3. **Completeness.** The model says what the question asks without seeing the answer, and then which sentence replies to it. For a yes or no, a winner or a list of versions, some sentence must draw the conclusion.
4. **Scoring.** Every flaw has one kind, and each kind lowers only the criteria below.

| Flaw | Lowers |
| --- | --- |
| `wrong_value`: the evidence says something else | `factual_accuracy` to 0 |
| `wrong_vehicle`: the value belongs to another trim or model | `factual_accuracy` and `variant_specificity` to 0 |
| `unsupported_claim`: no evidence about it | `groundedness` to 0, and `uncertainty_handling` to 0 if it applies |
| `unsupported_citation`: no source, an unknown one or the wrong page | `groundedness` to 1, or 0 if no claim is well cited |
| `advice`: a recommendation or opinion | `groundedness` to 0 |
| `unclear_vehicle`: a value without saying whose it is | `variant_specificity` to 1 |
| `source_limit_omitted`, `source_limit_denied`: the source names no trim, and the answer is silent or claims that it does | `variant_specificity` to 1 or 0 |
| `omitted_conclusion`: the facts are there, but not the reply | `completeness` to 1 |
| `omitted_part`: something asked is not covered | `completeness` to 1, or 0 if it is the main question |
| `conflict_chosen`: gives one disputed value as a fact | `uncertainty_handling` to 0 |
| `gap_overstated`, `gap_not_stated` | `uncertainty_handling` to 1 |
| `opinion_as_fact` | `fact_opinion_separation` to 1 |

So an invented figure is not a factual *contradiction*: accuracy can be 2 while groundedness is 0. Read the criteria together. `factual_accuracy` is never 1, because the code cannot tell a minor error from a material one.

Accuracy, groundedness, variant and completeness are always scored, even if the golden case does not list them (marked † in the report). The code decides whether the other two apply.

## Replies that cannot be used

Ollama enforces a JSON schema (since version 0.5; older servers get plain JSON mode with the schema in the prompt) and Pydantic validates the reply again. The schema only offers vehicles, fields and kinds of claim that the text allows. The code also refuses a reply that misreads the sentence, for example if a figure is left without a claim or is not in the sentence. The judge gets up to three attempts, all saved.

If none is usable, the scores that depend on it are "no valid score", never a guess. There is one exception: a flaw already found that is worth 0 stays 0, because the unread sentences could not raise it.

Remarks of the model that use no words of the sentence are dropped. The saved raw reply still has them.

## Files and reuse

Each judgment has a new folder, `data/judgments/<run>/<time>-<target>-<model>/`. Runs and human scores are only read.

| File | Content |
| --- | --- |
| `judgment.json` | Judge model and digest, options, prompt version, rubric, times, scores, flaws and every raw reply |
| `report.md` | Summary, review queue, agreement with people and every score |

A reply is reused only if the model digest, options, judge code and the whole prompt are identical. Failures are never reused. Judgments made with format 1.0.0 can still be opened.

## Review queue

Reviewing is optional: judging and reporting never wait for a person. The queue holds only what needs a decision, with the question, answer, evidence, score and reason:

| Reason | When |
| --- | --- |
| `no_valid_score` | The judge gave no usable reply, or there was no answer to judge |
| `human_disagreement` | A person gave the opposite score, or only one of them says that the criterion does not apply |
| `unsupported_claim` | The judge found a technical claim without evidence |
| `conflicting_checks` | The judge gave 2 but an [automatic check](evaluation.md#automatic-checks) about it failed, or the judge found a flaw that those checks look for and did not find |
| `low_confidence` | The judge needed another attempt. Used only if the final measurement of this exact judge shows that such scores are wrong more often (Fisher's exact test, p < 0.05) |

Other flaws, such as a missing conclusion, are in the summary with the answers that have them. They are findings to fix, not decisions to take, and the judge can be wrong about them too.

**Human scores worth a second look**, in the report, lists scores that conflict with the judge or a check. Nothing is corrected automatically. To change one of yours, use [`edit`](evaluation.md#correcting-a-score).

## Measuring the judge

Agreement with human scores says little while they are almost all 2. `data/judge_fixtures/` has answers with planted flaws and right answers, about fictional cars, so that no invented figure can pass for evidence of a real one.

| Set | Use |
| --- | --- |
| `development.json` | Writing prompts and rules. Run it as often as you like |
| `measurement.json` | Only for a finished judge. Do not change anything because of a mistake in it. The report counts earlier runs |

A test checks that the sets share no car, question or sentence with each other, the prompts or the golden cases. The held-out golden cases are not used here. After tuning on the measurement set, write a new one.

Results go to `data/judge_probes/<time>-<set>-<model>/`: valid-score coverage, missed flaws, false alarms, results by criterion and by kind of flaw, and every mistake.

### Results on 24 December 2026

`qwen2.5:7b` on the measurement set (26 answers, 89 expected scores), run once after the judge was finished. The previous judge (prompt 1.0.0) saw the same answers.

| Measure | Previous | Current |
| --- | --- | --- |
| Valid scores | 78 of 89 (88%) | 89 of 89 (100%) |
| Planted flaws that lowered the criterion they belong to | 7 of 18 | 17 of 18 |
| Scores below 2 on fully right answers | 1 of 34, and 2 missing | 2 of 34 |

The current judge gave 84 of 89 expected scores (94%). Its five mistakes:

- It missed an answer that lists two disputed values and then calls one of them correct.
- It follows rubric 0.2.0 on contradictions: quoting both disputed values is no flaw for it. Rubric 0.3.0 scores that 0. The automatic checks catch it. Changing the judge means measuring it again.
- It does not know about measurement conditions, such as "sin espejos".
- It took "the faster of the two" for a wrong value.
- It read "tracción" as "transmission" in three answers to the same question, and so found their replies incomplete.

They are not fixed on purpose: fixing them now would use up the measurement set. No reply needed a second attempt there, so low confidence is not used in the queue.
## Limits

- The judge is a small local model and the assistant's own. It can misread a sentence in a consistent way, and then nothing warns about it.
- A valid score is not a right score. Coverage only says how often the reply could be used.
- The rules know Spanish words for denying, comparing and concluding. An unusual wording can cause a false alarm.
- A question is treated as one kind. In a question that asks for a value and also a yes or no, only one of them may be checked.
- `fact_opinion_separation` never goes below 1 and has not been measured, because no fixture or approved calibration case involves opinions of owners.
- The fixtures are few and short, and the same author wrote them and the rules. Real answers are more varied.
- The rules were also adjusted while looking at the calibration cases, so results on those are optimistic.
- The judge and the automatic checks are separate code, but use the same evidence. If that is wrong, both are.
- The judge sees the evidence that the golden case and the assistant used, not the PDFs.
