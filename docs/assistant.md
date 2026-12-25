# Assistant

`POST /api/v1/chat` answers one question in Spanish from the reviewed evidence in SQLite, using a local model through Ollama. It is a testbed for evaluation, so it prefers a plain correct answer to a fluent doubtful one.

## How an answer is made

1. **Interpret** (`vocabulary.py`, `retrieval.py`). Fixed patterns find the vehicles, years and fields in the question. No model is involved, so the same question always retrieves the same evidence.
2. **Retrieve** (`retrieval.py`). A read-only SQLite connection returns each field as a verified fact, a dispute, a pending value or a gap, with its source and page.
3. **Word** (`prompt.py`, `ollama.py`). The model receives **only verified facts** and writes short sentences, each naming the facts it used. The JSON schema allows only retrieved ids.
4. **Check** (`checks.py`). Each sentence is accepted or refused. If any is refused, the model gets one more attempt with the reasons.
5. **Complete** (`notes.py`, `service.py`). The server adds any fact the model left out, then comparisons, disputes, gaps, wrong premises and source limits, all in fixed wording.

If there is no verified fact to word, or the question carries instructions for the assistant, the model is not called and the server words the answer. See [Security](security.md).

## What is checked

A sentence is refused if it:

- states a number, unit, gearbox, fuel or drivetrain that is not in the facts it cites;
- gives a value to the wrong vehicle, dimension or consumption cycle, or leaves that unclear;
- cites unknown evidence, or cites a disputed or pending value;
- compares, judges, recommends, approximates or confirms something;
- denies a value, unless the source itself states the absence;
- names a trim or year we do not hold, spells large numbers in words, or is not in Spanish;
- uses any word outside a closed list, the cited facts and the names of our vehicles.

Document text is treated as data. Only values in a form that the server itself writes reach the model, inside JSON. Anything else is held back until a person reviews it. Page excerpts and notes are never sent.

The assistant does not read the golden dataset.

## Response

| Field | Content |
| --- | --- |
| `answer` | Full text with citation numbers and a list of sources |
| `statements` | Each sentence, its citations, and whether the `model` or the `system` wrote it |
| `citations` | Source, URL and page. No page means that the whole document was consulted, as for a gap |
| `variants` | The exact vehicles the question resolved to |
| `evidence` | Everything retrieved, with its kind and review status |
| `warnings` | `missing`, `disputed`, `pending`, `no_trim`, `not_covered`, `premise`, `fallback` or `guardrail` |
| `trace_id` | Identifies this answer in the local traces. Also in the `X-Trace-Id` header, for errors too |
| `feedback_token` | Needed to rate this answer. Null if its trace could not be saved |
| `generation` | Mode, model, attempts, time, and why any sentence was refused. The refused text itself is not returned |

`generation.mode` matters for evaluation, because it shows how much of the answer is the model's work:

- `model`: it worded every fact.
- `mixed`: the server added some facts.
- `fallback`: none of its text passed.
- `no_model`: it was not called, because there was nothing verified to word.
- `guarded`: it was not called, because the question looked like an attack.

Errors: 411 or 413 for a request of undeclared or excessive size, 422 for an invalid question, 503 if Ollama or the model is unavailable, 504 if it times out.

## Settings

| Variable | Default |
| --- | --- |
| `CAR_OLLAMA_URL` | `http://127.0.0.1:11434` |
| `CAR_OLLAMA_MODEL` | `qwen2.5:7b` |
| `CAR_OLLAMA_TIMEOUT` | `90` seconds per model call |

Questions are sent to that address, so keep it local if they should not leave your machine.

## Known limits

- Each question stands alone. "¿Y el Highline?" does not remember the previous vehicle.
- Interpretation depends on known words. An unusual phrasing may not be recognized, and a vehicle outside the project's candidate list ("comparado con un Corolla") is silently ignored when it is named next to one we hold.
- A sentence is limited to known words, but a false sentence made only of those words is conceivable.
- Questions with conditions ("menos de 7 segundos") get the relevant facts, not a filtered list.
- The checks can refuse a correct sentence. The fact is then shown unworded.
- Because the server writes comparisons and abstentions, a good result on those questions says little about the model itself.
