# Observability

Every question, evaluation case and judged answer leaves a trace: what was done, how long it took, how many tokens it used and how it ended. Everything stays on this computer, in one SQLite file.

The file is `data/local/observability.db`, next to the evidence database but separate from it: the assistant still cannot write to the evidence. Set `CAR_TRACES_PATH` to use another place. Git ignores it.

## Traces

Each trace has a random `trace_id`, returned with the answer and in the `X-Trace-Id` header. A real one, for a comparison of two vehicles just after the model was loaded:

```text
chat_request                      12,459 ms  ok        mode=model retries=0
  input_guardrails                   0.1 ms  ok        category=none action=allow …
  evidence_retrieval                 3.1 ms  ok        vehicles=2 fields=1 facts=2 …
  content_guardrails                 0.0 ms  ok
  answer_generation               12,454 ms  ok        category=none action=allow …
    llm_generation                12,450 ms  ok        prompt_tokens=484 output_tokens=78 …
    output_validation                4.0 ms  ok        attempt=1 refused_problems=0
```

- A second attempt adds another `llm_generation` and `output_validation`.
- `deterministic_fallback` appears when the server words facts itself. The mode `fallback` is stricter: no sentence of the model was accepted.
- `status` is `ok`, `error` or `rejected` (an invalid request). `error_category` is a fixed code, such as `model_timeout`.

| Workflow | One trace for each | Linked to |
| --- | --- | --- |
| `chat` | request | its feedback |
| `evaluation` | case of a run | `run_id` and case. `run.json` keeps the `trace_id` |
| `judge` | judged answer | `run_id`, `judgment_id`, and `origin_trace_id`: the trace in which the answer was written |

Runs saved before tracing have no `trace_id`, so their judge traces have no origin. The judge's measurement (`probe`) and the security evaluation are not traced.

### What is never stored

Questions, prompts, replies, answers, error messages and tokens. A span accepts only known attribute names, and any text that is not a short code is replaced by `[redacted]`. The one exception is a question that the user sends on purpose with a proposal.

If a trace cannot be saved, the user still gets the answer, without rating buttons, and a warning is logged.

## Model usage and cost

Token counts and inference times are the ones Ollama reports. If it does not report one, it is stored as empty and shown as "not reported"; it is never estimated or counted as 0. Assistant and judge are counted apart. Replies that the judge reuses from an earlier judgment make no call and use no tokens.

Local inference costs 0 in API bills. **That does not include hardware or electricity.**

For a paid model, set `CAR_PRICING_FILE` to a JSON file with its prices per million tokens:

```json
{"currency": "USD", "models": {"model-name": {"input_per_million": 1.0, "output_per_million": 2.0}}}
```

These figures are examples, not real prices. A paid model without a price shows "unknown". If some calls have no token count, the cost is shown as "at least".

## Feedback

👍 and 👎 appear below each answer. A bad rating can have a reason from a fixed list; there is no free text, which could hold personal data.

- **Ownership.** Each answer comes with a random token, of which only a hash is stored. Without it nobody can rate that answer. The page forgets it when it is reloaded.
- **Duplicates.** Sending the same opinion again changes nothing, also if two arrive at once.
- **Corrections.** A different opinion replaces the current one. Every version is kept in `feedback_revision`.

Feedback never changes evidence or golden cases.

## From a bad answer to an evaluation case

1. The user rates an answer 👎 and presses "Proponer como caso de evaluación". Only now is the question stored, and the server checks that it is the one that was asked.
2. A reviewer lists the proposals with `candidates`, then runs `accept` or `dismiss`. Both ask for the reviewer token. Dismissing erases the question, and so does changing the rating to 👍 before the decision.
3. For an accepted one, the reviewer **writes** a draft in the golden dataset, in their own words. No command copies the question there.
4. The draft becomes official only with `python -m app.golden approve`, as any other case. See the [Golden dataset guide](golden-dataset.md).

## Commands

Run from `backend/`, with the virtual environment active.

| Command | Effect |
| --- | --- |
| `python -m app.observability summary` | Prints every metric. `--workflow chat` limits it |
| `python -m app.observability report` | Writes them to `data/reports/observability.md` |
| `python -m app.observability traces` | Lists the newest traces. `--status error` shows failures |
| `python -m app.observability trace ID` | Shows the steps of one trace. The first characters of the id are enough |
| `python -m app.observability candidates` | Lists the proposals |
| `python -m app.observability accept ID`, `dismiss ID` | Records your decision |

## Limits

- Percentiles use measured values (nearest rank). With few traces, p95 is just the slowest one.
- Traces are never deleted automatically. To start again, stop the backend and delete the file; that also deletes the feedback.
- Traces are linked inside one process and one file. They use W3C-sized ids, but no trace context is accepted from or sent to other services, and there is no OpenTelemetry export.
- Feedback has no user accounts: it shows opinions about answers, not about how many people agree.
- The first call after a pause includes loading the model, which `load_ms` in the file shows.
