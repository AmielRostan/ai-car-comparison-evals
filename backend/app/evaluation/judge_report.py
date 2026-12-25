"""Markdown report that puts the judge, people and the automatic checks side by side."""

from collections import Counter
from statistics import median

from app.evaluation.comparison import (
    Comparison,
    agreement,
    check_status,
    compare,
    doubts_about_human,
    explains_nothing,
)
from app.evaluation.review_queue import QueueItem, queue_lines, summary_lines
from app.evaluation.review_store import SavedReview
from app.ingestion.report import markdown_table
from app.schemas.evaluation import EvaluationRun
from app.schemas.judging import JudgmentRun, Verdict

TARGETS = {
    "final": "Final answer: everything the user saw, including sentences written by server code",
    "model": "Only the model's sentences that reached the user, already filtered by the assistant",
    "draft": "The model's first reply, before the assistant's checks. The model is never asked for "
    "comparisons, gaps or conclusions, so low completeness here is partly by design",
}


def _shown(score: int | None) -> str:
    return "–" if score is None else str(score)


def _verdict(verdict: Verdict) -> str:
    return {"failed": "no valid score", "not_applicable": "–"}.get(
        verdict.status, _shown(verdict.score)
    )


def _setup(run: EvaluationRun, judgment: JudgmentRun) -> list[str]:
    judge = judgment.judge
    attempts = [
        a.duration_ms for c in judgment.cases for v in (*c.verdicts, *c.calls) for a in v.attempts
    ]  # reused replies have none
    reused = sum(bool(v.reused_from) for c in judgment.cases for v in c.calls or c.verdicts)
    lines = [
        f"- **Judged text:** {TARGETS[judgment.target]}",
        f"- **Judge:** {judge.model.name}, {judge.model.quantization}, digest "
        f"`{(judge.model.digest or 'unknown')[:12]}`, prompt {judge.prompt_version}, code "
        f"`{judge.judge_code_sha256[:12]}`",
        f"- **Options:** {', '.join(f'{k} {v}' for k, v in judge.options.items())}; up to "
        f"{judge.max_attempts} attempts per question; output enforced by Ollama: {judge.output_format or 'json_schema'}",
        f"- **Assistant model:** {judgment.assistant_model}",
        f"- **Rubric:** {judgment.rubric_version} (`{judgment.rubric_sha256[:12]}`)",
        f"- **Time:** {judgment.started_at} to {judgment.finished_at}",
        f"- **Calls to the judge:** {len(attempts)}"
        + (f", median {median(attempts) / 1000:.1f} s, max {max(attempts) / 1000:.1f} s"
           if attempts else "")
        + f". Replies reused from earlier identical inputs: {reused}",
        "",
    ]  # fmt: skip
    if judge.model.name == run.model.name:
        lines += ["⚠️ The judge is the assistant's own model, so it may favor its own style.", ""]
    return lines


def _agreement_row(name: str, pairs: list) -> list[object]:
    a = agreement(pairs)
    return [
        name,
        a.pairs,
        f"{a.equal}/{a.pairs} ({a.equal / a.pairs:.0%})" if a.pairs else "–",
        ", ".join(f"{h}→{j}: {n}" for (h, j), n in a.outcomes.items() if h != j) or "none",
        a.serious,
        a.unscored,
        "–" if a.kappa is None else f"{a.kappa:.2f}",
    ]


def _humans(judgment: JudgmentRun, found: Comparison) -> list[str]:
    lines = ["## Agreement with people", ""]
    if not found.pairs:
        return [*lines, "Nobody has scored these answers. Human scoring is optional.", ""]
    header = ["Criterion", "Scores compared", "Equal", "Disagreements (human→judge)", "Serious",
              "Judge gave none", "Weighted kappa"]  # fmt: skip
    rows = [_agreement_row(f"`{name}`", pairs) for name, pairs in found.by_criterion().items()]
    rows.append(_agreement_row("**All**", found.pairs))
    explained = [p for p in found.pairs if not explains_nothing(p.human.rationale)]
    rows.append(_agreement_row("Only human scores with a real explanation", explained))
    lines += markdown_table(header, rows)
    lines += [
        "Serious means opposite ends of the scale, or only one of them says that the criterion "
        "does not apply.",
        "",
    ]
    if judgment.split == "calibration":
        lines += ["**Exploratory:** these are calibration cases, and too few for conclusions.", ""]
    human = {p.human.score for p in found.pairs if p.human.score is not None}
    if len(human) == 1:
        lines += [
            f"**Every human score is {human.pop()}.** Agreement then only measures how often the "
            "judge also gives that score. It cannot show whether the judge finds real errors, a "
            "judge that always gave it would agree 100%, and kappa has no meaning.",
            "",
        ]
    different = [p for p in found.pairs if p.gap or p.one_says_not_applicable]
    if different:
        different.sort(key=lambda p: (not p.serious, p.case_key))
        lines += [
            "### Disagreements",
            "",
            *markdown_table(
                ["Case", "Criterion", "Human", "Human's reason", "Judge", "Judge's reason", "Quote"],
                [
                    [
                        p.case_key + (" (serious)" if p.serious else ""),
                        f"`{p.human.criterion}`",
                        f"{_shown(p.human.score)} ({p.reviewer})",
                        p.human.rationale,
                        _verdict(p.judge),
                        p.judge.flaw or p.judge.rationale,
                        p.judge.quote or "–",
                    ]
                    for p in different
                ],
            ),
        ]
    return lines + _doubtful(judgment, found)


def _doubtful(judgment: JudgmentRun, found: Comparison) -> list[str]:
    rows = [
        [p.case_key, f"`{p.human.criterion}`", f"{_shown(p.human.score)} ({p.reviewer})",
         p.human.rationale, "; ".join(doubts)]
        for p in found.pairs
        if (doubts := doubts_about_human(p, found.results[p.case_key], judgment.target))
    ]  # fmt: skip
    empty = sum(explains_nothing(p.human.rationale) for p in found.pairs)
    lines = [
        "### Human scores worth a second look",
        "",
        "Human scores are provisional. A row here is a doubt, not a correction: the judge or the "
        "check may be the one that is wrong.",
        "",
    ]
    if rows:
        lines += markdown_table(["Case", "Criterion", "Score", "Reason given", "Doubt"], rows)
    if empty:
        lines += [
            f"{empty} of {len(found.pairs)} human scores have no real explanation (for example "
            "«si»), so nobody can check them. They are weak evidence for calibrating a judge.",
            "",
        ]
    elif not rows:
        lines += ["None.", ""]
    return lines


def _checks(judgment: JudgmentRun, found: Comparison) -> list[str]:
    counts: Counter = Counter()
    for case in judgment.cases:
        for v in case.verdicts:
            status = check_status(found.results[case.case_key], judgment.target, v.criterion)
            if status and v.status == "scored":
                counts[v.criterion, status, v.score < 2] += 1
    rows = [
        [f"`{c}`", counts[c, "pass", False], counts[c, "fail", True], counts[c, "pass", True],
         counts[c, "fail", False]]
        for c in dict.fromkeys(key[0] for key in counts)
    ]  # fmt: skip
    return [
        "## Judge against the automatic checks",
        "",
        "The checks are fixed rules that use no LLM. They verify values, vehicles and citations, "
        "but not conclusions.",
        "",
        *markdown_table(
            ["Criterion", "Neither found a flaw", "Both did", "Only the judge", "Only the checks"],
            rows,
        ),
    ]


def _case(judgment: JudgmentRun, found: Comparison, number: int) -> list[str]:
    case = judgment.cases[number]
    result = found.results[case.case_key]
    lines = [f"### {case.case_key}", "", f"**Question:** {result.output.question}", ""]
    if case.skipped:
        return [*lines, f"Not judged: {case.skipped}.", ""]
    human = {}
    for p in found.pairs:
        if p.case_key == case.case_key:
            human.setdefault(p.human.criterion, []).append(_shown(p.human.score))
    return [
        *lines,
        *markdown_table(
            ["Criterion", "Judge", "Human", "Checks", "Confidence", "Reason", "Quote", "Written by"],
            [
                [
                    f"`{v.criterion}`" + ("" if v.in_golden_case else " †"),
                    _verdict(v),
                    ", ".join(human.get(v.criterion, ["not scored"])),
                    check_status(result, judgment.target, v.criterion) or "–",
                    v.confidence or "–",
                    v.rationale,
                    v.quote or "–",
                    v.quote_origin or "–",
                ]
                for v in case.verdicts
                if v.status != "not_applicable"
            ],
        ),
    ]  # fmt: skip


def build_judge_report(
    run: EvaluationRun,
    judgment: JudgmentRun,
    reviews: list[SavedReview],
    queue: list[QueueItem],
    confidence_note: str,
) -> str:
    found = compare(run, judgment, reviews)
    lines = [
        f"# Judge report for {run.run_id}",
        "",
        f"Judgment `{judgment.judgment_id}`. Generated by `python -m app.evaluation`; do not edit "
        "by hand. An LLM judge is not an oracle: treat its scores as a guide to what to check.",
        "",
    ]
    if judgment.split == "test":
        lines += ["**Held-out split. Do not tune the assistant or the judge on it.**", ""]
    lines += ["## Summary", "", *summary_lines(judgment, found, queue)]
    lines += [
        "Flaws and points to decide are different things: a flaw that the judge and a check agree on "
        "needs a fix, not a decision. There is no total, because it would hide a serious flaw.",
        "",
        "## Review queue",
        "",
        "Optional. Only what a person has to decide.",
        "",
        *(queue_lines(queue, "###") or ["Empty. That does not prove that every answer is right.", ""]),
        confidence_note,
        "",
    ]
    lines += _humans(judgment, found) + _checks(judgment, found)
    lines += [
        "## Every score",
        "",
        "† The golden case does not list this criterion; the judge adds it. Human scores exist "
        "only for listed criteria.",
        "",
    ]
    for number in range(len(judgment.cases)):
        lines += _case(judgment, found, number)
    lines += ["## Setup", "", *_setup(run, judgment)]
    return "\n".join(lines).rstrip() + "\n"
