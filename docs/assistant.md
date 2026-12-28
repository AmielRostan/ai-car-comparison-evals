# Assistant

`POST /api/v1/chat` answers one question in Spanish from the reviewed evidence in SQLite, using a local model through Ollama. It is a testbed for evaluation, so it prefers a plain correct answer to a fluent doubtful one.

## How an answer is made

1. **Interpret** (`vocabulary.py`, `vehicles.py`, `retrieval.py`). Fixed patterns find the vehicles, years and fields in the question. No model is involved, so the same question always retrieves the same evidence. A trim counts only together with a model: "la Highline" alone gets a request to name the model, because several models have one.
2. **Retrieve** (`retrieval.py`). A read-only SQLite connection returns each field as a verified fact, with its source and page, or says that it is disputed, pending or missing. **Unverified values never leave this step**: see [Evidence policy](#evidence-policy).
3. **Word** (`prompt.py`, `ollama.py`). The model receives **only verified facts** and writes short sentences, each naming the facts it used. The JSON schema allows only retrieved ids.
4. **Check** (`checks.py`). Each sentence is accepted or refused. If any is refused, the model gets one more attempt with the reasons.
5. **Complete** (`notes.py`, `service.py`). The server adds any fact the model left out, then comparisons, disputes, gaps, wrong premises and source limits, all in fixed wording. To compare three or more vehicles it does not call the model: see [Comparisons](#comparisons).

If there is no verified fact to word, or the question carries instructions for the assistant, the model is not called and the server words the answer. See [Security](security.md).

## Evidence policy

Only values that a person verified are used to answer, compare or calculate.

| State of the value | What the person asking gets |
| --- | --- |
| Verified | The value, with its source and page |
| Pending | That no value is verified yet, so it is unknown. No value, source or page |
| Contradictory and not settled | That the evidence disagrees. No value, source or page |
| Verified, but a pending claim disagrees | The verified value, and that another one is under dispute. Not the other value |
| Rejected or in quarantine | The same as if we had nothing |
| Not given by the source | That our evidence does not state it, with the document consulted |

- Unknown is never worded as "no". If the question states a figure for something unknown, the assistant does not say whether it is right.
- The review screen still shows pending and rejected values. It reads the database through its own endpoint.
- Trim names are shown as printed, such as "LTZ 2.2D AWD AT", even if the engine they suggest is not verified. They identify the variant.

### Comparisons

**Nothing asked is dropped in silence.** `topics.py` reads the broad words of a question:

- "capacidad" or "espacio" means seats, third row and boot. "Prestaciones" means power, torque, acceleration and top speed.
- "Equipamiento" has no field of its own. The answer says so, and shows only the related verified facts: gearbox, drivetrain and third row.
- Subjects without data (brakes, weight, screens, price...) are named as not available.
- If a list such as "diferencias en potencia, X y torque" has an item nobody recognizes, the answer says that a part is unanswered. It does not repeat the user's words.

**Three or more vehicles** get a table (`comparison.py`), written by the server alone. Every verified fact is a cell with its citation, so the model could only repeat them. `generation.mode` is `table`.

- Trims of one model share a column only if all their cells are equal.
- An empty cell says "sin dato verificado", "sin verificar" or "en disputa".
- Below, one sentence for each numeric field gives the highest value (or the lowest, for acceleration and consumption) and then the others. With more than eight fields, only the main ones get a sentence.
- Values with different conditions are shown but not ranked.
- The difference between each pair is given only if the question asks for it ("de a pares").

**Two vehicles** are still worded by the model, and the server adds the difference and whatever the model left out.

`GET /api/v1/chat/coverage` lists the vehicles with verified values and example questions that those values answer. The screen reads it each time it opens.

**Measurement conditions.** Some sheets print how a value was measured: "sin / con espejos", "con 3° fila de asientos rebatida". That condition is part of the fact, so it travels with the value to the model, the checks, the answer and the `evidence` of the reply: "1.849 mm (sin espejos)".

- It is a code in `technical_specification.measurement_condition`, with its wording in `backend/app/wording.py`. Free text does not fit in the column.
- A sentence that gives the value without its condition is refused. Values with different conditions, or with a condition on one side only, are not compared.
- If the sheet does not say, nothing is recorded or guessed.
- Reviewers' notes (`extraction_note`, `review_reason` and the notes of a source) are internal. The assistant never shows them. The only thing taken from them is that a source names no trim.

**Asking prices** are not technical evidence. They have their own path, described below, and never appear in `evidence` or `citations`.

## Observed adverts

`backend/app/listings` reads `market_listing`. It is separate from `backend/app/chat/retrieval.py`, which still reads verified specifications only. Adverts are found and worded by the server: **the model never receives them**.

| Step | File |
| --- | --- |
| Read, clean, find duplicates and doubts | `store.py` |
| Understand budget, currency, exchange rate, model, year and mileage | `request.py` |
| Filter, order and word the result | `search.py` |

A question about adverts, prices, a budget or what to buy adds `listings` to the reply. If it asks for technical fields too, both parts are answered, each from its own source.

- **Price.** An asking price seen on a date. The reply says that it is not a current offer or a valuation, and whether a person has reviewed the adverts.
- **Currency.** Pesos and dollars are never converted or ranked together. The only exception is a rate written in the question ("el dólar está a 1.500"), and the reply says that the rate is the user's and was not checked.
- **Budget.** Adverts are `within`, `above` (up to 25% over a single limit, so USD 20.000 reaches USD 25.000) or `other_currency` (cannot be compared). A range given by the user is not widened. An amount with no clear currency filters nothing, and the reply asks for the currency.
- **Identity.** The trim is what the advert says, or nothing. No advert is linked to an exact variant. An advert whose title names another model is left out. A model with no adverts is reported, never replaced.
- **Body type.** SUV or sedan is a classification of this project (`SEDANS` in `store.py`), not a fact from the advert.
- **Doubts.** Missing mileage, trim or year; a copy of a page that could not be opened; signs of modifications; more than 30 days since it was seen. Rejected adverts are not shown. Possible duplicates are hidden in the chat and optional in the **Listings** view. Nothing checks whether an advert is still online.
- **Text from strangers.** Titles and places are cleaned, and hidden if they look like instructions. Research notes stay internal; only fixed warnings come out of them.
- **Recommendation.** It names one advert to look at first only if it leads in at least two of price, year and mileage, or in the one the user prioritises. It gives the reasons, what adverts cannot prove, and what to check before buying. It never says anything about condition, reliability, comfort or running costs.

`GET /api/v1/listings` returns every advert for the **Listings** view.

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
| `evidence` | Every field looked up, with its kind. Only a `fact` has a value |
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

- A vehicle exists for the assistant only once a person has verified at least one of its values. Until then the answer is that there is no evidence, even if claims are waiting for review.
- Each question stands alone. "¿Y el Highline?" does not remember the previous vehicle.
- Interpretation depends on known words. An unusual phrasing may not be recognized, and a vehicle outside the project's candidate list ("comparado con un Corolla") is silently ignored when it is named next to one we hold.
- A sentence is limited to known words, but a false sentence made only of those words is conceivable.
- Questions with conditions ("menos de 7 segundos") get the relevant facts, not a filtered list.
- The checks can refuse a correct sentence. The fact is then shown unworded.
- Because the server writes comparisons and abstentions, a good result on those questions says little about the model itself.
