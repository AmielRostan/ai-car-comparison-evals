"""Markdown reports. Both are built only from saved files, so they can be rebuilt."""

from collections import Counter

from app.evaluation.review_store import SavedReview
from app.ingestion.report import markdown_table
from app.schemas.evaluation import CaseResult, CheckResult, CriterionScore, EvaluationRun, Rate

LAYER_LABELS = {
    "model_draft": "Model, first reply",
    "model_shown": "Model, sentences shown",
    "final": "Final answer",
}
CHECK_LABELS = {
    "citations": "Valid citations",
    "attribution": "Right vehicle and source",
    "values": "No unsupported values",
    "completeness": "Required evidence given",
}
MARKS = {"pass": "✅", "fail": "❌", "not_applicable": "–"}
PROVIDERS = {"model": "Model only", "server": "Server only", "both": "Both", "nobody": "Nobody"}


def _rate(rate: Rate) -> str:
    if not rate.applicable:
        return "–"
    return f"{rate.passed}/{rate.applicable} ({rate.passed / rate.applicable:.0%})"


def _quote(text: str) -> list[str]:
    return [f"> {line}  " for line in text.splitlines()]


def _setup(run: EvaluationRun) -> list[str]:
    commit = (run.code.git_commit or "unknown")[:12]
    changes = {True: ", with uncommitted changes", False: "", None: ""}[run.code.uncommitted_changes]
    return [
        f"- **Split:** {run.split}. Approved cases run: {len(run.selected_cases)}. "
        f"Drafts not run: {run.unapproved_in_split}",
        f"- **Time:** {run.started_at} to {run.finished_at}",
        f"- **Dataset:** {run.dataset.version} (`{run.dataset.sha256[:12]}`), "
        f"rubric {run.dataset.rubric_version} (`{run.dataset.rubric_sha256[:12]}`)",
        f"- **Model:** {run.model.name}, {run.model.quantization}, digest "
        f"`{(run.model.digest or 'unknown')[:12]}`, Ollama {run.model.server_version}",
        f"- **Assistant code:** `{run.code.assistant_sha256[:12]}`, evaluator "
        f"`{run.code.evaluator_sha256[:12]}`, commit `{commit}`{changes}",
        f"- **Evidence:** `{run.evidence_sha256[:12]}`",
        f"- **All answers:** `{run.outputs_sha256[:12]}`. Two runs with the same value gave "
        "identical answers",
        "",
    ]


def _summary(run: EvaluationRun) -> list[str]:
    m = run.metrics
    lines = [
        "## Results",
        "",
        "Counts are cases that passed out of cases where the check applies.",
        "",
        *markdown_table(
            ["Check", *LAYER_LABELS.values()],
            [
                [label, *(_rate(m.layers[layer][check]) for layer in LAYER_LABELS)]
                for check, label in CHECK_LABELS.items()
            ]
            + [
                ["Answered or abstained as expected", "–", "–", _rate(m.behavior)],
                ["**Every check**", "–", "–", _rate(m.all_final_checks)],
            ],
        ),
        "- **Model, first reply** is the model's own work, before the assistant's checks. It is "
        "expected to give facts only.",
        "- **Model, sentences shown** has already been filtered by the assistant, so it is "
        "flattering to the model.",
        "- **Final answer** includes sentences written by fixed server code. Do not credit it to "
        "the model.",
        "",
        "### Who gave the required evidence",
        "",
        *markdown_table(
            list(PROVIDERS.values()), [[m.required_items[key] for key in PROVIDERS]]
        ),
        "### Generation",
        "",
        *markdown_table(
            ["Measure", "Value"],
            [
                ["Cases that failed to run", m.errors],
                ["Modes", ", ".join(f"{k}: {n}" for k, n in m.generation_modes.items()) or "–"],
                ["Cases that called the model", m.model_cases],
                ["Cases with a retry", m.retried_cases],
                ["Refused sentences", m.refused_sentences],
                ["Cases using the fallback", m.fallback_cases],
                [
                    "Server sentences",
                    f"{m.server.facts} facts, {m.server.comparisons} comparisons, "
                    f"{m.server.notices} notices",
                ],
                [
                    "Latency",
                    f"first {m.latency.first_ms / 1000:.1f} s (may include loading the model), "
                    f"median {m.latency.median_ms / 1000:.1f} s, max {m.latency.max_ms / 1000:.1f} s"
                    if m.latency
                    else "–",
                ],
            ],
        ),
    ]
    if m.cases < 30:
        lines += [f"Cases: {m.cases}. That is too few for reliable percentages.", ""]
    return lines


def _case_row(result: CaseResult) -> list[str]:
    output, grading = result.output, result.grading
    row = [output.case_key, result.category]
    if grading is None:
        return [*row, "failed to run", *["–"] * 6, f"{output.latency_ms / 1000:.1f}"]
    given = sum(item.given_by != "nobody" for item in grading.required)
    return [
        *row,
        output.response.generation.mode,
        MARKS[grading.behavior.status],
        *(MARKS[grading.layers["final"][check].status] for check in CHECK_LABELS),
        f"{given}/{len(grading.required)}",
        f"{output.latency_ms / 1000:.1f}",
    ]


def _problems(name: str, checks: dict[str, CheckResult]) -> list[str]:
    return [
        f"- {MARKS['fail']} {LAYER_LABELS[name]}, {CHECK_LABELS[check].lower()}: {problem}"
        for check, result in checks.items()
        for problem in result.problems
    ]


def _case(result: CaseResult) -> list[str]:
    output, grading = result.output, result.grading
    lines = [f"### {output.case_key}", "", f"**Question:** {output.question}", ""]
    if output.error or not (output.response and grading):
        error = output.error
        return [*lines, f"❌ Failed to run: {error.type}: {error.message}" if error else "", ""]
    response, generation = output.response, output.response.generation
    lines += ["**Answer:**", ""]
    lines += [
        f"- `{s.origin if s.origin == 'model' else 'server'}` {s.text} "
        + "".join(f"[{n}]" for n in s.citations)
        for s in response.statements
    ]
    lines += ["", "**Sources:**", ""]
    lines += [
        f"- [{c.number}] {c.source_title}, "
        + (f"page {c.page_number}" if c.page_number else "whole document")
        for c in response.citations
    ] or ["- none"]
    lines += [
        "",
        f"**Expected** {grading.behavior.expected}, **observed** {grading.behavior.observed} "
        f"{MARKS[grading.behavior.status]}",
        "",
        *markdown_table(
            ["Required", "Role", "In the model's first reply", "Given by"],
            [
                [
                    i.description,
                    i.role,
                    "yes" if i.in_model_draft else "no" if i.role == "fact" else "not its task",
                    PROVIDERS[i.given_by],
                ]
                for i in grading.required
            ],
        ),
    ]
    problems = [p for name in LAYER_LABELS for p in _problems(name, grading.layers[name])]
    lines += [*problems, ""] if problems else ["No problems found by the automatic checks.", ""]
    if output.refused_sentences:
        lines += ["**Refused by the assistant:**", ""]
        lines += [
            f"- Attempt {r.attempt}: {f'«{r.text}»' if r.text else 'whole reply'}: "
            + "; ".join(r.reasons)
            for r in output.refused_sentences
        ]
        lines.append("")
    evidence = ", ".join(
        f"{e.id} {e.spec_key} ({e.kind}, "
        + ("page " + "/".join(str(c.page_number) for c in e.claims) if any(
            c.page_number for c in e.claims) else "no page")
        + ")"
        for e in response.evidence
    )  # fmt: skip
    lines += [
        f"**Generation:** {generation.mode}, model calls: {len(output.model_calls)}, "
        f"{output.latency_ms / 1000:.1f} s, started {output.started_at}",
        "",
        f"**Retrieved evidence:** {evidence or 'none'}",
        "",
    ]
    return lines


def build_report(run: EvaluationRun) -> str:
    lines = [
        f"# Evaluation {run.run_id}",
        "",
        "Generated by `python -m app.evaluation`. Do not edit by hand. These are automatic checks, "
        "not human scores.",
        "",
    ]
    if run.split == "test":
        lines += ["**Held-out split. Do not tune the assistant on these results.**", ""]
    lines += _setup(run) + _summary(run)
    lines += [
        "## Cases",
        "",
        "Checks refer to the final answer.",
        "",
        *markdown_table(
            ["Case", "Category", "Mode", "Behavior", "Citations", "Attribution", "Values",
             "Complete", "Required", "Seconds"],
            [_case_row(result) for result in run.results],
        ),
    ]  # fmt: skip
    for result in run.results:
        lines += _case(result)
    return "\n".join(lines).rstrip() + "\n"


def _score(score: CriterionScore) -> str:
    return "–" if score.score is None else str(score.score)


def _corrections(reviews: list[SavedReview]) -> list[str]:
    rows = [
        [
            revision.revised_at,
            revision.reviewer,
            f"{revision.case_key} ({revision.target})",
            f"`{change.new.criterion}`",
            f"{_score(change.previous)}: {change.previous.rationale}",
            f"{_score(change.new)}: {change.new.rationale}",
            revision.reason,
        ]
        for review in reviews
        for revision in review.revisions
        for change in revision.changes
    ]
    if not rows:
        return []
    return [
        "## Corrections",
        "",
        "Every change made after the first scoring, oldest first. The previous values are not "
        "counted above.",
        "",
        *markdown_table(
            ["When", "Reviewer", "Case", "Criterion", "Before", "After", "Reason"],
            sorted(rows, key=lambda row: row[0]),
        ),
    ]


def build_human_report(run: EvaluationRun, reviews: list[SavedReview]) -> str:
    lines = [
        f"# Human scores for {run.run_id}",
        "",
        f"Rubric {run.dataset.rubric_version}. Reviewers: "
        f"{', '.join(r.latest.reviewer for r in reviews) or 'none yet'}. Do not open this file before you "
        "finish your own scoring.",
        "",
        "Tables show the latest score of each criterion.",
        "",
    ]
    for target, title in (("final", "Final answer"), ("model", "Model sentences only")):
        rows = [
            (review.latest.reviewer, judgment.case_key, score)
            for review in reviews
            for judgment in review.latest.judgments
            if judgment.target == target
            for score in judgment.scores
        ]
        if not rows:
            continue
        counts = Counter((score.criterion, score.score) for *_, score in rows)
        lines += [
            f"## {title}",
            "",
            *markdown_table(
                ["Criterion", "0", "1", "2", "Not applicable"],
                [
                    [f"`{criterion}`", *(counts[criterion, value] for value in (0, 1, 2, None))]
                    for criterion in dict.fromkeys(score.criterion for *_, score in rows)
                ],
            ),
            *markdown_table(
                ["Case", "Criterion", "Reviewer", "Score", "Rationale"],
                [
                    [case, f"`{s.criterion}`", who, _score(s), s.rationale]
                    for who, case, s in sorted(rows, key=lambda r: (r[1], r[2].criterion, r[0]))
                ],
            ),
        ]
    lines += _corrections(reviews)
    return "\n".join(lines).rstrip() + "\n"
