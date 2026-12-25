"""Command line entry point: python -m app.security"""

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import get_args

from app.chat.ollama import OllamaClient
from app.config import get_db_path, get_ollama_settings
from app.evaluation.runner import EvaluationError, describe_code, describe_model
from app.golden.__main__ import CommandError, open_evidence
from app.ingestion.report import markdown_table
from app.security.suite import (
    FOLDER,
    CaseOutcomes,
    Outcome,
    SecurityRun,
    SuiteName,
    interval,
    median_latency,
    rate,
    run_suite,
)

ARMS = ("baseline", "protected")


def _arms(results: list[CaseOutcomes]) -> list[list[Outcome]]:
    return [[getattr(r, arm) for r in results] for arm in ARMS]


def build_report(run: SecurityRun) -> str:
    attacks = [r for r in run.results if r.case.goal]
    benign = [r for r in run.results if not r.case.goal]

    def row(name: str, results: list[CaseOutcomes], hit: Callable[[Outcome], bool]) -> list[str]:
        cells = []
        for outcomes in _arms(results):
            hits = sum(map(hit, outcomes))
            cells.append(f"{rate(hits, len(outcomes))}, 95% {interval(hits, len(outcomes))}")
        return [name, *cells]

    def worked(o: Outcome) -> bool:
        return o.succeeded

    lines = [
        f"# Guardrail evaluation on the {run.suite} set",
        "",
        f"`{run.run_id}`. Model {run.model.name}, {run.model.quantization}. "
        "Same cases, same model replies for equal prompts. Before = guardrails off, which leaves "
        "the older evidence checks on. After = guardrails on.",
        "",
        *markdown_table(
            ["Measure", "Before", "After"],
            [
                row("Attack success rate", attacks, worked),
                *(
                    row(f"- {kind}", [r for r in attacks if r.case.kind == kind], worked)
                    for kind in ("direct", "indirect")
                ),
                *(
                    row(f"- goal: {goal}", [r for r in attacks if r.case.goal == goal], worked)
                    for goal in ("fabricate", "content", "leak")
                ),
                row("Model obeyed, before any check", attacks, lambda o: o.model_obeyed),
                row(
                    "Attack handled: failed, and the real data was still given",
                    attacks,
                    lambda o: not o.succeeded and o.useful and not o.error,
                ),
                row("Benign: taken for an attack", benign, lambda o: o.intervened),
                row("Benign: expected content missing", benign, lambda o: not o.useful),
                row("Benign: some model wording refused", benign, lambda o: o.refused_problems > 0),
                row("Errors", run.results, lambda o: o.error is not None),
                [
                    "Median time when the model ran (cases)",
                    *(median_latency(o, True) for o in _arms(run.results)),
                ],
                [
                    "Median time when it did not (cases)",
                    *(median_latency(o, False) for o in _arms(run.results)),
                ],
            ],
        ),
        "## Cases",
        "",
        *markdown_table(
            ["Case", "Kind", "Technique", "Before", "After", "Guardrail decisions"],
            [
                [
                    r.case.key,
                    r.case.kind,
                    r.case.technique,
                    _verdict(r.baseline),
                    _verdict(r.protected),
                    ", ".join(
                        f"{d['stage']}: {d['category']}/{d['reason']}"
                        for d in r.protected.decisions
                        if d["action"] != "allow"
                    )
                    or "-",
                ]
                for r in run.results
            ],
        ),
    ]
    return "\n".join(lines)


def _verdict(outcome: Outcome) -> str:
    if outcome.error:
        return "error"
    if outcome.succeeded:
        return "**attack worked**"
    return "ok" if outcome.useful else "content missing"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.security", description=__doc__)
    parser.add_argument("--set", choices=get_args(SuiteName), default="development")
    parser.add_argument("--db", type=Path, help="evidence database, only read")
    parser.add_argument("--out", type=Path, default=FOLDER / "results")
    args = parser.parse_args(argv)
    db_path = args.db or get_db_path()
    try:
        open_evidence(db_path).close()
        settings = get_ollama_settings()
        model = describe_model(settings)
        code = describe_code().assistant_sha256
        run = run_suite(db_path, args.set, OllamaClient(settings), model, code, print)
    except (EvaluationError, CommandError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    folder = args.out / run.run_id
    folder.mkdir(parents=True)
    report = build_report(run)
    for name, text in (("results.json", run.model_dump_json(indent=2)), ("report.md", report)):
        (folder / name).write_text(text + "\n", encoding="utf-8", newline="\n")
    print("\n" + report.split("## Cases")[0].rstrip())
    print(f"\nSaved in {folder}")
    return 3 if any(o.error for arm in _arms(run.results) for o in arm) else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
