"""Reads traces and turns them into metrics. Never writes."""

import json
import sqlite3
from collections import Counter, defaultdict
from math import ceil

from pydantic import BaseModel

from app.observability.pricing import LOCAL_NOTE, Cost, Pricing, cost_of
from app.observability.store import TraceStore
from app.observability.tracing import Status, Value, Workflow

MODEL_MODES = ("model", "mixed", "fallback")  # answers for which the model was called


class Percentiles(BaseModel):
    count: int
    p50_ms: float
    p95_ms: float
    max_ms: float


class Share(BaseModel):
    part: int
    whole: int


class GuardrailCount(BaseModel):
    stage: str
    category: str
    action: str
    reason: str
    count: int


class ModelUsage(BaseModel):
    role: str
    provider: str
    model: str | None
    calls: int
    calls_without_tokens: int  # failed, or the server did not say
    prompt_tokens: int  # of the calls that reported them
    output_tokens: int
    inference: Percentiles | None  # as measured by the model server
    output_tokens_per_second: float | None
    cost: Cost


class FeedbackCounts(BaseModel):
    up: int
    down: int
    corrected: int
    reasons: dict[str, int]
    candidates: dict[str, int]


class Summary(BaseModel):
    workflow: Workflow | None
    first_trace: str | None
    last_trace: str | None
    traces: dict[str, dict[str, int]]  # by workflow and status
    latency: dict[str, Percentiles]  # finished traces, by workflow
    spans: dict[str, Percentiles]
    errors: dict[str, int]
    modes: dict[str, int]
    fallback: Share  # answers in which no sentence of the model was accepted
    server_added_facts: Share  # answers that the server had to complete
    retried: Share
    guardrails: list[GuardrailCount]
    usage: list[ModelUsage]
    cost_note: str
    feedback: FeedbackCounts


class TraceRow(BaseModel):
    trace_id: str
    workflow: Workflow
    status: Status
    error_category: str | None
    started_at: str
    duration_ms: float
    mode: str | None
    retries: int
    run_id: str | None
    judgment_id: str | None
    case_key: str | None
    origin_trace_id: str | None
    model_calls: int
    prompt_tokens: int | None  # None if there was no call or no count
    output_tokens: int | None
    rating: str | None


class SpanRow(BaseModel):
    span_id: str
    parent_id: str | None
    depth: int
    name: str
    start_ms: float
    duration_ms: float
    status: Status
    error_category: str | None
    attributes: dict[str, Value]
    model: str | None = None
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    inference_ms: float | None = None


class TraceDetail(TraceRow):
    spans: list[SpanRow]
    judged_by: list[str]  # judge traces about this answer


def percentiles(values: list[float]) -> Percentiles | None:
    """Nearest rank: always a value that was really measured."""
    if not values:
        return None
    ordered = sorted(values)

    def at(share: float) -> float:
        return ordered[ceil(share * len(ordered)) - 1]

    return Percentiles(count=len(ordered), p50_ms=at(0.5), p95_ms=at(0.95), max_ms=ordered[-1])


def _by_name(rows: list[sqlite3.Row], name: str) -> dict[str, Percentiles]:
    groups: dict[str, list[float]] = defaultdict(list)
    for row in rows:
        groups[row[name]].append(row["duration_ms"])
    return {key: percentiles(values) for key, values in groups.items()}


def _usage(rows: list[sqlite3.Row], pricing: Pricing) -> list[ModelUsage]:
    groups: dict[tuple, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        groups[row["role"], row["provider"], row["model"]].append(row)
    found = []
    for (role, provider, model), calls in groups.items():
        uncounted = sum(c["prompt_tokens"] is None or c["output_tokens"] is None for c in calls)
        prompt = sum(c["prompt_tokens"] or 0 for c in calls)
        output = sum(c["output_tokens"] or 0 for c in calls)
        timed = [c for c in calls if c["output_tokens"] is not None and c["output_ms"]]
        seconds = sum(c["output_ms"] for c in timed) / 1000
        found.append(
            ModelUsage(
                role=role,
                provider=provider,
                model=model,
                calls=len(calls),
                calls_without_tokens=uncounted,
                prompt_tokens=prompt,
                output_tokens=output,
                inference=percentiles([c["total_ms"] for c in calls if c["total_ms"] is not None]),
                output_tokens_per_second=round(sum(c["output_tokens"] for c in timed) / seconds, 1)
                if seconds
                else None,
                cost=cost_of(pricing, provider, model, prompt, output, uncounted),
            )
        )
    return sorted(found, key=lambda u: (u.role, u.model or ""))


def summarize(store: TraceStore, pricing: Pricing, workflow: Workflow | None = None) -> Summary:
    chosen, values = ("WHERE t.workflow = ?", (workflow,)) if workflow else ("", ())
    with store.connect() as connection:

        def rows(select: str, more: str = "") -> list[sqlite3.Row]:
            return connection.execute(f"{select} {chosen} {more}", values).fetchall()

        traces = rows("SELECT * FROM trace t", "ORDER BY t.started_at")
        spans = rows("SELECT s.* FROM span s JOIN trace t USING (trace_id)", "ORDER BY s.position")
        calls = rows(
            "SELECT c.* FROM llm_call c JOIN span s USING (span_id) JOIN trace t USING (trace_id)"
        )
        opinions = rows("SELECT f.* FROM feedback f JOIN trace t USING (trace_id)")
        proposed = rows("SELECT c.status FROM candidate c JOIN trace t USING (trace_id)")
    statuses: dict[str, Counter] = defaultdict(Counter)
    for trace in traces:
        statuses[trace["workflow"]][trace["status"]] += 1
    answers = [t for t in traces if t["mode"] in MODEL_MODES]
    decisions = Counter()
    for span in spans:
        a = json.loads(span["attributes"])
        if "action" in a:
            key = (span["name"], a.get("category"), a["action"], a.get("reason"))
            decisions[tuple(map(str, key))] += 1
    return Summary(
        workflow=workflow,
        first_trace=traces[0]["started_at"] if traces else None,
        last_trace=traces[-1]["started_at"] if traces else None,
        traces={name: dict(counts) for name, counts in statuses.items()},
        latency=_by_name([t for t in traces if t["status"] == "ok"], "workflow"),
        spans=_by_name([s for s in spans if s["parent_id"]], "name"),
        errors=dict(Counter(t["error_category"] for t in traces if t["error_category"])),
        modes=dict(Counter(t["mode"] for t in traces if t["mode"])),
        fallback=Share(part=sum(t["mode"] == "fallback" for t in answers), whole=len(answers)),
        server_added_facts=Share(part=sum(t["mode"] == "mixed" for t in answers), whole=len(answers)),
        retried=Share(part=sum(t["retries"] > 0 for t in answers), whole=len(answers)),
        guardrails=[
            GuardrailCount(stage=stage, category=category, action=action, reason=reason, count=n)
            for (stage, category, action, reason), n in decisions.most_common()
        ],
        usage=_usage(calls, pricing),
        cost_note=LOCAL_NOTE,
        feedback=FeedbackCounts(
            up=sum(o["rating"] == "up" for o in opinions),
            down=sum(o["rating"] == "down" for o in opinions),
            corrected=sum(o["revision"] > 1 for o in opinions),
            reasons=dict(Counter(o["reason"] for o in opinions if o["reason"])),
            candidates=dict(Counter(c["status"] for c in proposed)),
        ),
    )


# A sum over no reported counts stays NULL, so an unknown is never shown as 0.
TRACE_QUERY = """
    SELECT t.*, f.rating, count(c.span_id) AS model_calls, sum(c.prompt_tokens) AS prompt_tokens,
        sum(c.output_tokens) AS output_tokens
    FROM trace t LEFT JOIN feedback f USING (trace_id)
        LEFT JOIN span s ON s.trace_id = t.trace_id LEFT JOIN llm_call c ON c.span_id = s.span_id
"""


def _row(row: sqlite3.Row) -> dict:
    return {name: row[name] for name in TraceRow.model_fields}


def list_traces(
    store: TraceStore, workflow: Workflow | None = None, status: Status | None = None, limit: int = 25
) -> list[TraceRow]:
    """The newest first."""
    with store.connect() as connection:
        rows = connection.execute(
            TRACE_QUERY + "WHERE (?1 IS NULL OR t.workflow = ?1) AND (?2 IS NULL OR t.status = ?2)"
            " GROUP BY t.trace_id ORDER BY t.started_at DESC, t.rowid DESC LIMIT ?3",
            (workflow, status, limit),
        ).fetchall()
    return [TraceRow(**_row(row)) for row in rows]


def load_trace(store: TraceStore, trace_id: str) -> TraceDetail | None:
    with store.connect() as connection:
        row = connection.execute(
            TRACE_QUERY + "WHERE t.trace_id = ? GROUP BY t.trace_id", (trace_id,)
        ).fetchone()
        if row is None:
            return None
        spans = connection.execute(
            """
            SELECT s.*, c.model, c.prompt_tokens, c.output_tokens, c.total_ms AS inference_ms
            FROM span s LEFT JOIN llm_call c USING (span_id)
            WHERE s.trace_id = ? ORDER BY s.position
            """,
            (trace_id,),
        ).fetchall()
        judged_by = connection.execute(
            "SELECT trace_id FROM trace WHERE origin_trace_id = ? ORDER BY started_at", (trace_id,)
        ).fetchall()
    depth: dict[str | None, int] = {None: -1}
    shown = []
    for span in spans:
        depth[span["span_id"]] = depth[span["parent_id"]] + 1
        shown.append(
            SpanRow(
                **{
                    **{k: span[k] for k in span.keys() if k in SpanRow.model_fields},
                    "attributes": json.loads(span["attributes"]),
                    "depth": depth[span["span_id"]],
                }
            )
        )
    return TraceDetail(**_row(row), spans=shown, judged_by=[r["trace_id"] for r in judged_by])
