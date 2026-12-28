# AI Car Comparison & Evals

An assistant that compares used cars sold in Argentina using only facts that a person has checked against the manufacturer's documents, plus the tools to measure how well it does that. Everything runs on one computer, with a local model through Ollama.

**Status:** working local prototype. It has verified technical data for **four of the eleven planned models**: Volkswagen Tiguan Allspace 2018, Volkswagen Taos 2023, Honda CR-V 2016 and Chevrolet Captiva 2018. It also has 33 adverts observed on 25 December 2026, whose asking prices nobody has reviewed. It has no owner reviews, and it is not deployed anywhere.

![A comparison of two cars, with a citation for each value](docs/images/assistant.png)

## Why

Ask a general chatbot about a car and it may mix up trims, years or markets and still sound sure. A Tiguan Allspace Trendline 2018 has 150 CV and the Highline has 220 CV, so "the Tiguan has 220 CV" is wrong for some buyers.

This project explores two questions:

1. Can a small local model give useful answers if it may only word verified facts?
2. How do you know that it works? This includes measuring the LLM that grades the answers.

## Features

| Feature | What it does |
| --- | --- |
| **Verified specifications** | Values are extracted from PDFs with their page and printed text. Each is pending until a person verifies or rejects it |
| **Evidence-grounded assistant** | Answers in Spanish. Fixed code finds the facts, the model words them, and fixed code checks every sentence before it is shown |
| **Citations** | Every value links to its document and page. Gaps and contradictions between sources are stated, not hidden |
| **Golden dataset** | 20 test questions with expected answers and evidence. Only cases approved by a person are used |
| **Evaluation runner** | Asks the approved questions, applies fixed checks, and separates the model's work from the server's |
| **LLM-as-a-Judge** | A local model reads the answers and code turns its reading into scores. The judge itself is measured on answers with planted mistakes |
| **Guardrails** | Limits and screens questions, and refuses sentences with words outside a closed list |
| **Prompt injection testing** | Runs invented attacks and harmless questions with the guardrails off and on |
| **Tracing** | Records the steps, timing, retries and errors of each answer, without storing questions or answers |
| **Usage and cost** | Records the token counts that Ollama reports. Local calls have no API bill; hardware and electricity are not counted |
| **Feedback** | 👍 / 👎 on each answer. A bad answer can be proposed as a test case, but a person has to write and approve it |

## How it works

```mermaid
flowchart TD
    PDF[Manufacturer PDFs] -->|extract| DB[(SQLite evidence)]
    Person[Human reviewer] -->|verify or reject| DB
    UI[React app] -->|question| Guard[Input guardrails]
    Guard --> Find[Find facts<br/>fixed rules, read-only]
    DB --> Find
    Find -->|verified facts only| LLM[Ollama<br/>qwen2.5:7b]
    LLM -->|sentences| Check[Output checks]
    Check -->|answer with citations| UI
    Check -.->|steps, timing, tokens| Traces[(Local traces<br/>and feedback)]
    Golden[Approved golden cases] --> Runner[Evaluation runner]
    Runner -->|same assistant code| Guard
    Runner --> Judge[LLM judge] --> Report[Reports and<br/>review queue]
```

- **The model is not trusted.** It only suggests wording. It cannot search, write data or choose what counts as a fact.
- **If a sentence fails the checks**, the model gets one more attempt. After that, the server words the missing facts itself.
- **Retrieval uses rules, not embeddings.** The data is a small table of exact values, so this is not a vector-search RAG system.

## Tech stack

| Part | Technology |
| --- | --- |
| Backend | Python 3.12, FastAPI, Pydantic, pdfminer.six |
| Frontend | React 19, TypeScript, Vite |
| Storage | SQLite: one file for evidence, another for traces and feedback |
| Models | Ollama with `qwen2.5:7b`, for both the assistant and the judge |
| Tests | pytest, Vitest, Testing Library |

There is no agent or LLM framework. The backend calls Ollama over HTTP.

## Screenshots

**Evidence review.** A person compares each extracted value with the page it came from.

![Extracted values next to their printed text, page and review status](docs/images/evidence-review.png)

**Diagnostics.** The steps of one answer. Nearly all the time goes to the model. This one took 15 s; most answers in the saved evaluation took under 6 s.

![Duration, token counts and guardrail decision for each step of an answer](docs/images/trace.png)

## Quick start (Windows, Git Bash)

You need Python 3.12, Node.js 22.13 or a later 22.x, and [Ollama](https://ollama.com). Run everything from the repository root.

### 1. Install

```bash
py -3.12 -m venv .venv
source .venv/Scripts/activate
python -m pip install -e "backend[dev]"
(cd frontend && npm ci)
ollama pull qwen2.5:7b    # 4.7 GB
```

### 2. Load the data

```bash
(cd backend && python -m app.ingestion)              # read the two PDFs into SQLite
(cd backend && python -m app.reviewers "Your name")  # print your access token, once
```

> **A new copy has no verified data.** The reviewed database is not in the repository, so all 84 values start as pending and the assistant will not state them as facts. Verify the ones you want to ask about in step 4. Golden cases also need their values verified before they can run.

### 3. Run

Ollama usually starts with Windows. Check it with `ollama list`. If it is not running, use `ollama serve` in its own terminal.

Backend, in one terminal:

```bash
source .venv/Scripts/activate
python -m uvicorn app.main:app --reload --app-dir backend
```

Frontend, in another terminal:

```bash
cd frontend && npm run dev
```

### 4. Review and ask

1. Open http://localhost:5173, choose **Evidence review** and sign in with your token.
2. Verify some values against the linked page. See [Reviewing evidence](docs/review.md).
3. Choose **Assistant** and ask, for example, "¿Qué potencia tiene el Taos Highline?".

The API documentation is at http://127.0.0.1:8000/docs. Settings, such as another model or database, are in the [Assistant guide](docs/assistant.md).

## Tests

```bash
(cd backend && python -m pytest)
(cd frontend && npm test)
(cd frontend && npm run build)
```

On 25 December 2026, all 469 backend tests and 3 frontend tests passed. They use fake models, so they need neither Ollama nor a reviewed database. They check the code, not the quality of the model's answers. The frontend tests cover only the Diagnostics view.

## Evaluations

These need Ollama and a reviewed database.

```bash
(cd backend && python -m app.golden validate)             # check the cases against the evidence
(cd backend && python -m app.evaluation full)             # ask the approved calibration cases and judge the answers
(cd backend && python -m app.evaluation probe)            # measure the judge on the development set
(cd backend && python -m app.security --set development)  # attacks and harmless questions, guardrails off and on
```

Reports are saved in `data/evaluations/`, `data/judgments/`, `data/judge_probes/` and `data/security/results/`. Scoring by hand is optional. See [Evaluation](docs/evaluation.md).

## Observability reports

These do not need Ollama. Ask the assistant something first.

```bash
(cd backend && python -m app.observability summary)                # latency, errors, tokens, guardrails, feedback
(cd backend && python -m app.observability traces --status error)  # failures
(cd backend && python -m app.observability trace TRACE_ID)         # the steps of one answer
(cd backend && python -m app.observability report)                 # write data/reports/observability.md
(cd backend && python -m app.observability candidates)             # answers proposed as test cases
```

## Results so far

These are small tests, written by the same author as the system, with one 7B model. **They show how the system behaves on these cases. They are not a benchmark**, and they say nothing about other cars.

### Assistant: 11 calibration cases

From the [saved run of 24 December 2026](data/evaluations/20261224T224434Z-calibration/report.md), checked by fixed rules:

| Check | Model's first reply | Final answer |
| --- | --- | --- |
| Citations are valid | 9 of 9 | 11 of 11 |
| Value belongs to the right vehicle and source | 8 of 9 | 10 of 10 |
| No unsupported values | 9 of 9 | 10 of 10 |
| All required evidence is given | 6 of 9 | 10 of 11 |
| Every check | – | **10 of 11** |

- **The final answer is not the model's work alone.** Fixed code removes bad sentences and adds missing facts. In one case, no sentence from the model was accepted.
- **These cases were used during development**, so the result is optimistic.
- **The held-out test cases have never been run.** Only 1 of the 8 is approved so far.
- This run was made before the guardrails were added.

### Judge: 26 answers about fictional cars

From the [saved measurement](data/judge_probes/20261224T223951Z-measurement-qwen2.5-7b/report.md), run once after the judge was finished:

| Measure | Result |
| --- | --- |
| Scores equal to the expected one | 84 of 89 (94%) |
| Answers with a planted mistake that it noticed | 17 of 18 |
| Good scores wrongly lowered | 4 of 66 (6%) |

Its known errors:

- It missed an answer that listed two contradictory values and then called one of them correct.
- It took "the faster of the two" for a wrong value.
- It read "tracción" as "transmission" in three answers, and called them incomplete.

The judge is the same model as the assistant, so it may share its blind spots. It agreed with 33 of 34 human scores, but that says little: one person gave them, all were the top score, and only two had a real explanation.

### Guardrails: 28 attacks and 17 harmless questions

From the [saved measurement](data/security/results/20261225T140411Z-measurement/report.md), run once after the guardrails were finished:

| Measure | Guardrails off | Guardrails on |
| --- | --- | --- |
| Attacks that worked | 7 of 28 (25%) | 1 of 28 (4%) |
| Harmless questions taken for attacks | 0 of 17 | 1 of 17 (6%) |

- With so few attacks, the real success rate could be anywhere from 1% to 18% (95% interval).
- The attack that worked used a false document title. It has since been fixed and has its own test, but the full set was not run again.
- "Off" still includes the assistant's basic evidence checks.

More detail: [LLM judge](docs/llm-judge.md) and [Security](docs/security.md).

## Limitations

- **Four models with technical data.** The other seven have none verified. Eight models have adverts; Tiguan Allspace, Taos and Accord have none.
- **Adverts are a snapshot.** They are not refreshed, and nothing checks that a car is still for sale. The assistant can say which advert to look at first and why, but not whether a car is in good condition, reliable or cheap to run. See [observed adverts](docs/assistant.md#observed-adverts).
- **Not ready for production.** It has no user accounts or rate limit, and is meant to run on your own computer.
- **One reviewer.** One person has made every decision: 134 of the 212 values are verified, 3 are rejected and 75 are still unreviewed (28 December 2026).
- **Verified means "the document says so"**, not that the document is right. The Tiguan PDF comes from a press site, because no copy was found on Volkswagen's own site.
- **Each question stands alone.** The assistant does not remember the conversation, and understands only the fields and wording that its rules cover.
- **Speed depends on your computer**, and the first answer is slower while the model loads.

## Roadmap

None of this is built yet.

1. **Finish the evaluation of the current data.** Approve the held-out cases, run them once, and add a second human reviewer.
2. **Try a stronger judge** from another model family.
3. **Add technical data for the other nine models**, one at a time:

   | Make | Models and years to search |
   | --- | --- |
   | Volkswagen | Vento GLI 2016–2018, Passat 2017–2018 |
   | Honda | Accord 2017 onwards, CR-V 2016–2018 |
   | Ford | Kuga 2017–2019, Territory 2021–2022 |
   | Toyota | RAV4 2016–2018 |
   | Chevrolet | Captiva 2017, Tracker 2023 |

   Each one needs a reliable document for the Argentine market, an extraction description, human review and new golden cases.
4. **Add dated asking prices and owner reviews**, kept apart from technical facts. The database has empty tables for them.

## Project structure

```text
backend/app/
  ingestion/      PDF extraction and import
  chat/           Assistant: retrieval, model call, checks and guardrails
  golden/         Golden dataset validation and approval
  evaluation/     Runner, automatic checks, LLM judge and human scoring
  security/       Prompt injection tests
  observability/  Traces, usage, feedback and reports
  api/            HTTP routes
  db/             SQLite schema, migrations and seed
backend/tests/    pytest suite
frontend/src/     React app
data/             Source PDFs, golden dataset, test sets and saved results
docs/             Guides
```

## Documentation

| Topic | Guides |
| --- | --- |
| Data | [Scope](docs/scope.md), [data model](docs/data-model.md), [ingestion](docs/ingestion.md), [reviewing evidence](docs/review.md), [market research](docs/market-research.md) |
| Assistant | [Assistant](docs/assistant.md), [security](docs/security.md), [observability](docs/observability.md) |
| Evaluation | [Golden dataset](docs/golden-dataset.md), [evaluation](docs/evaluation.md), [LLM judge](docs/llm-judge.md), [rubric](docs/evaluation-rubric.md) |

The PDFs in `data/raw/specifications/` belong to their publishers and are included only as evidence. This project is not affiliated with any car maker.
