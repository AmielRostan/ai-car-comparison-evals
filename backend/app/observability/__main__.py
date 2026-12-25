"""Command line entry point: python -m app.observability"""

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from app.config import REPO_ROOT, get_db_path, get_traces_path
from app.golden.__main__ import CommandError, ask_token, open_evidence
from app.ingestion.report import markdown_table
from app.observability.metrics import (
    Percentiles,
    Share,
    Summary,
    TraceDetail,
    TraceRow,
    list_traces,
    load_trace,
    summarize,
)
from app.observability.pricing import Cost, PricingError, load_pricing
from app.observability.store import StoreError, TraceStore
from app.observability.tracing import Status, Workflow
from app.reviewers import find_reviewer

DEFAULT_REPORT = REPO_ROOT / "data" / "reports" / "observability.md"


def _ms(value: float) -> str:
    return f"{value:.1f}" if value < 100 else f"{value:,.0f}"


def _share(share: Share) -> str:
    rate = f" ({share.part / share.whole:.0%})" if share.whole else ""
    return f"{share.part} of {share.whole}{rate}"


def _latencies(name: str, found: dict[str, Percentiles]) -> list[str]:
    rows = [
        [key, str(p.count), _ms(p.p50_ms), _ms(p.p95_ms), _ms(p.max_ms)]
        for key, p in sorted(found.items(), key=lambda item: -item[1].p95_ms)
    ]
    return markdown_table([name, "Count", "p50 ms", "p95 ms", "Max ms"], rows)


def _counts(name: str, found: dict[str, int]) -> list[str]:
    if not found:
        return ["None.", ""]
    rows = [[key, str(n)] for key, n in sorted(found.items(), key=lambda item: -item[1])]
    return markdown_table([name, "Count"], rows)


def _cost(cost: Cost) -> str:
    if cost.amount is None:
        return "unknown: no price"
    kind = " (local, no API bill)" if cost.billing == "local" else ""
    return f"{'' if cost.complete else 'at least '}{cost.amount:g} {cost.currency}{kind}"


def _tokens(value: int | None) -> str:
    return "not reported" if value is None else f"{value:,}"


def build_summary(summary: Summary) -> str:
    if not summary.traces:
        return "# Assistant observability\n\nNo traces yet. Ask the assistant something first.\n"
    f = summary.feedback
    return "\n".join(
        [
            "# Assistant observability",
            "",
            f"Traces from {summary.first_trace} to {summary.last_trace}"
            + (f", only {summary.workflow}." if summary.workflow else "."),
            "",
            "## Traces",
            "",
            *markdown_table(
                ["Workflow", *get_args(Status)],
                [[w, *(str(c.get(s, 0)) for s in get_args(Status))] for w, c in summary.traces.items()],
            ),
            "Errors and rejections:",
            "",
            *_counts("Category", summary.errors),
            "## Latency",
            "",
            "Workflows count successful traces only; steps count all. Percentiles are measured values "
            "(nearest rank), so with few traces "
            "p95 is close to the maximum.",
            "",
            *_latencies("Workflow", summary.latency),
            *_latencies("Step", summary.spans),
            "## Answers",
            "",
            f"- Fallback, no sentence of the model was accepted: {_share(summary.fallback)}",
            f"- Completed by the server: {_share(summary.server_added_facts)}",
            f"- Needed a second attempt: {_share(summary.retried)}",
            "",
            "Shares are of the answers for which the model was called.",
            "",
            *_counts("Mode", summary.modes),
            "## Guardrail decisions",
            "",
            *markdown_table(
                ["Step", "Category", "Action", "Reason", "Count"],
                [[g.stage, g.category, g.action, g.reason, str(g.count)] for g in summary.guardrails],
            ),
            "## Model usage",
            "",
            *markdown_table(
                [
                    "Role", "Model", "Calls", "Without token counts", "Prompt tokens",
                    "Generated tokens", "Inference p50 / p95 ms", "Tokens per second", "Cost",
                ],
                [
                    [
                        u.role,
                        u.model or "unknown",
                        str(u.calls),
                        str(u.calls_without_tokens),
                        _tokens(None if u.calls == u.calls_without_tokens else u.prompt_tokens),
                        _tokens(None if u.calls == u.calls_without_tokens else u.output_tokens),
                        f"{_ms(u.inference.p50_ms)} / {_ms(u.inference.p95_ms)}"
                        if u.inference
                        else "not reported",
                        str(u.output_tokens_per_second or "not reported"),
                        _cost(u.cost),
                    ]
                    for u in summary.usage
                ],
            ),
            summary.cost_note,
            "",
            "## Feedback",
            "",
            f"- Good: {f.up}",
            f"- Bad: {f.down}",
            f"- Corrected at least once: {f.corrected}",
            "",
            *_counts("Reason", f.reasons),
            "Proposed evaluation cases:",
            "",
            *_counts("Status", f.candidates),
        ]
    )  # fmt: skip


def trace_lines(rows: list[TraceRow]) -> list[str]:
    return [
        f"{r.trace_id}  {r.started_at}  {r.workflow:<10} {r.status:<8} {_ms(r.duration_ms):>7} ms  "
        + "  ".join(
            filter(None, [r.case_key, r.mode, r.error_category, r.rating and f"rated {r.rating}"])
        )
        for r in rows
    ] or ["No traces."]


def detail_lines(trace: TraceDetail) -> list[str]:
    links = {
        "run": trace.run_id,
        "judgment": trace.judgment_id,
        "case": trace.case_key,
        "judged answer": trace.origin_trace_id,
        "judged by": ", ".join(trace.judged_by),
        "rating": trace.rating,
    }
    lines = [
        f"Trace {trace.trace_id}",
        f"{trace.workflow}, {trace.status}, {trace.started_at}, {_ms(trace.duration_ms)} ms, "
        f"retries: {trace.retries}",
        *(f"{name}: {value}" for name, value in links.items() if value),
        "",
    ]
    for span in trace.spans:
        name = "  " * span.depth + span.name
        facts = [f"{k}={v}" for k, v in span.attributes.items() if v is not None]
        if span.name == "llm_generation":
            facts += [
                f"prompt_tokens={_tokens(span.prompt_tokens)}",
                f"output_tokens={_tokens(span.output_tokens)}",
                f"inference_ms={'not reported' if span.inference_ms is None else _ms(span.inference_ms)}",
            ]
        state = span.status if span.status == "ok" else f"{span.status}: {span.error_category}"
        lines.append(f"{name:<32}{_ms(span.duration_ms):>8} ms  {state:<8}  {' '.join(facts)}")
    return lines


def _reviewer(db_path: Path) -> str:
    connection = open_evidence(db_path)
    try:
        reviewer = find_reviewer(connection, ask_token().strip())
    finally:
        connection.close()
    if reviewer is None:
        raise CommandError("this access token is not valid; nothing was changed")
    return reviewer.name


def _full_id(store: TraceStore, start: str) -> str:
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT trace_id FROM trace WHERE substr(trace_id, 1, length(?1)) = ?1 LIMIT 2", (start,)
        ).fetchall()
    if len(rows) != 1:
        raise CommandError(f"{'several traces start' if rows else 'no trace starts'} with {start!r}")
    return rows[0]["trace_id"]


def _candidates(store: TraceStore) -> list[str]:
    with store.connect() as connection:
        rows = connection.execute(
            "SELECT c.*, f.reason FROM candidate c JOIN feedback f USING (trace_id)"
            " ORDER BY c.proposed_at"
        ).fetchall()
    return [
        f"{r['trace_id']}  {r['status']:<9} {r['reason'] or 'no reason':<13} "
        + (f"{r['question']!r}" if r["question"] else "(question erased)")
        for r in rows
    ] or ["Nobody has proposed a case."]


def run(args: argparse.Namespace) -> None:
    db_path = args.db or get_db_path()
    store = TraceStore(get_traces_path(db_path))
    if not store.path.is_file():
        raise CommandError(f"{store.path} does not exist yet. Ask the assistant something first.")
    if args.command in ("summary", "report"):
        text = build_summary(summarize(store, load_pricing(), args.workflow))
        if args.command == "summary":
            print(text)
            return
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8", newline="\n")
        print(f"Report: {args.report}")
    elif args.command == "traces":
        print("\n".join(trace_lines(list_traces(store, args.workflow, args.status, args.limit))))
    elif args.command == "trace":
        print("\n".join(detail_lines(load_trace(store, _full_id(store, args.trace_id)))))
    elif args.command == "candidates":
        print("\n".join(_candidates(store)))
    else:
        trace_id = _full_id(store, args.trace_id)
        decision = {"accept": "accepted", "dismiss": "dismissed"}[args.command]
        store.decide(trace_id, decision, _reviewer(db_path))
        print(f"{trace_id} was {decision}.")
        if decision == "accepted":
            print(
                "The golden dataset was not changed. To make it a case, write a draft yourself in "
                "data/golden/golden_dataset.json:\n"
                "  1. Word the question again, without personal data.\n"
                "  2. Use the calibration split, because this failure is already known.\n"
                "  3. Run: python -m app.golden validate\n"
                "  4. Approve it: python -m app.golden approve CASE"
            )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.observability", description=__doc__)
    parser.add_argument("--db", type=Path, help="evidence database; traces are read next to it")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, text in (
        ("summary", "print every metric"),
        ("report", "write the same metrics to a file"),
        ("traces", "list traces, the newest first"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--workflow", choices=get_args(Workflow))
        if name == "report":
            command.add_argument("--report", type=Path, default=DEFAULT_REPORT)
        if name == "traces":
            command.add_argument("--status", choices=get_args(Status), help="error lists failures")
            command.add_argument("--limit", type=int, default=25)
    commands.add_parser("candidates", help="answers proposed as evaluation cases")
    for name, text in (
        ("trace", "show the steps of one trace"),
        ("accept", "agree that a proposal deserves a case; asks for your reviewer token"),
        ("dismiss", "reject a proposal and erase its question; asks for your reviewer token"),
    ):
        commands.add_parser(name, help=text).add_argument("trace_id", help="or its first characters")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    try:
        run(parser.parse_args(argv))
    except (CommandError, StoreError, PricingError, sqlite3.Error, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
