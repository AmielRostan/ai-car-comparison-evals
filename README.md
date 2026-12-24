# AI Car Comparison & Evals

A local-first app for comparing used cars originally sold in Argentina. It is built evidence-first, as groundwork for RAG, golden datasets, LLM-as-a-Judge calibration and observability.

**Current stage: foundation.** The database holds 11 candidate model names with the year ranges to search. It contains no specifications, prices, reviews or golden cases, and there is no LLM integration.

## Setup (Git Bash on Windows)

Requires Python 3.12 and Node.js 22.12 or newer. Run from the repository root.

```bash
py -3.12 -m venv .venv            # skip if .venv already exists
source .venv/Scripts/activate
python -m pip install -e "backend[dev]"
(cd frontend && npm ci)
```

## Run

Backend, in one terminal:

```bash
source .venv/Scripts/activate
python -m uvicorn app.main:app --reload --app-dir backend
```

Frontend, in a second terminal:

```bash
cd frontend && npm run dev
```

- App: http://localhost:5173
- API docs: http://127.0.0.1:8000/docs

The SQLite database is created and seeded on first start at `data/local/car_comparison.db`. Set `CAR_DB_PATH` to use another location.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Liveness check |
| `GET /api/v1/vehicle-candidates` | Seeded candidates and their search year ranges |

## Test and build

```bash
(cd backend && python -m pytest)
(cd frontend && npm run build)
```

## Layout

```text
backend/app/api/           HTTP routes
backend/app/repositories/  SQL queries
backend/app/schemas/       Pydantic models (API and golden dataset file)
backend/app/db/            SQLite schema, initialization and seed
backend/tests/             pytest suite
frontend/src/              React app
data/golden/               Golden dataset (empty)
docs/                      Scope, data model and evaluation docs
```

## Documentation

- [Project scope and candidates](docs/scope.md)
- [Data model and provenance rules](docs/data-model.md)
- [Golden dataset guide](docs/golden-dataset.md)
- [Evaluation rubric](docs/evaluation-rubric.md)
