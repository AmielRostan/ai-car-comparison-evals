"""The review queue: only what a person has to decide.

A flaw that the judge found is not here by itself. It is in the summary. It enters the queue
if nobody can tell whether it is right, or if being wrong about it would be serious.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Literal, get_args

from app.evaluation.comparison import Comparison, Pair, check_status, failed_checks
from app.evaluation.material import list_records, target_text
from app.ingestion.report import markdown_table
from app.schemas.golden import Criterion, GoldenCase
from app.schemas.judging import JudgmentRun, Mistake, Verdict

Reason = Literal[
    "no_valid_score",
    "human_disagreement",
    "unsupported_claim",
    "conflicting_checks",
    "low_confidence",
]
WHY: dict[Reason, str] = {
    "no_valid_score": "The judge gave no valid score",
    "human_disagreement": "A person and the judge disagree seriously",
    "unsupported_claim": "The answer makes a technical claim without evidence",
    "conflicting_checks": "The judge and the automatic checks contradict each other",
    "low_confidence": "The judge needed a second attempt, which has meant more mistakes",
}
# The checks look for these too, so finding one that they passed is a contradiction. They cannot
# see a missing conclusion or an opinion, so those are not.
CHECKED: set[Mistake] = {
    "wrong_value", "wrong_vehicle", "unsupported_claim", "unsupported_citation", "conflict_chosen",
}  # fmt: skip


@dataclass(frozen=True)
class Entry:
    """One thing to decide about one criterion of one answer."""

    reason: Reason
    detail: str
    criterion: Criterion | None = None  # None if the whole answer could not be judged
    verdict: Verdict | None = None


@dataclass
class QueueItem:
    case_key: str
    question: str
    answer: str
    evidence: list[str]
    entries: list[Entry] = field(default_factory=list)


def _entries(
    verdict: Verdict, status: str | None, failed: dict[str, list[str]], pairs: list[Pair],
    use_confidence: bool,
) -> Iterable[Entry]:  # fmt: skip
    def entry(reason: Reason, detail: str) -> Entry:
        return Entry(reason, detail, verdict.criterion, verdict)

    if verdict.status == "failed":
        yield entry("no_valid_score", verdict.rationale)
        return
    for pair in pairs:
        if pair.serious:
            given = "n" if pair.human.score is None else pair.human.score
            yield entry(
                "human_disagreement",
                f"{pair.reviewer} gave {given} ({pair.human.rationale}) and the judge "
                f"{'n' if verdict.score is None else verdict.score}",
            )
    if verdict.status != "scored":
        return
    kinds = {f.mistake for f in verdict.findings}
    if verdict.criterion == "groundedness" and "unsupported_claim" in kinds:
        found = [f.detail for f in verdict.findings if f.mistake == "unsupported_claim"]
        yield entry("unsupported_claim", "; ".join(found))
    # Judgments made before findings existed only have the score.
    checked = kinds & CHECKED or (not verdict.findings and verdict.score == 0)
    if verdict.score == 2 and status == "fail":
        problems = "; ".join(p for ps in failed.values() for p in ps[:3])
        yield entry("conflicting_checks", f"the judge found no flaw, but a check failed: {problems}")
    elif verdict.criterion != "completeness" and checked and status == "pass":
        yield entry("conflicting_checks", "the checks about this found no flaw, but the judge did")
    if use_confidence and verdict.confidence == "low":
        yield entry("low_confidence", "the first reply of the judge could not be used")


def build_queue(
    judgment: JudgmentRun, cases: list[GoldenCase], found: Comparison, use_confidence: bool
) -> list[QueueItem]:
    """Cases with something to decide, the ones with more reasons first."""
    by_key, queue = {c.case_key: c for c in cases}, []
    for judged in judgment.cases:
        result = found.results[judged.case_key]
        item = QueueItem(judged.case_key, result.output.question, "(there is no answer)", [])
        if result.output.response:
            item.answer = target_text(result, judgment.target) or item.answer
            item.evidence = [str(r) for r in list_records(by_key[judged.case_key], result)]
        if judged.skipped:
            item.entries.append(Entry("no_valid_score", f"not judged: {judged.skipped}"))
        for verdict in judged.verdicts:
            failed = failed_checks(result, judgment.target, verdict.criterion)
            pairs = [
                p for p in found.pairs
                if (p.case_key, p.human.criterion) == (judged.case_key, verdict.criterion)
            ]  # fmt: skip
            status = check_status(result, judgment.target, verdict.criterion)
            item.entries += _entries(verdict, status, failed, pairs, use_confidence)
        if item.entries:
            queue.append(item)
    return sorted(queue, key=lambda i: (-len({e.reason for e in i.entries}), i.case_key))


def _shown(verdict: Verdict) -> str:
    return "no valid score" if verdict.score is None else f"{verdict.score}"


def queue_lines(queue: list[QueueItem], level: str = "##") -> list[str]:
    """Everything needed to decide, without opening another file."""
    lines = []
    for item in queue:
        lines += [f"{level} {item.case_key}", "", f"**Question:** {item.question}", "", "**Answer:**", ""]
        lines += [f"> {line}  " for line in item.answer.splitlines()]
        lines += ["", "**Evidence:**", "", *(f"- {record}" for record in item.evidence), ""]
        lines += ["**Why it needs you:**", ""]
        by_criterion: dict[Criterion | None, list[Entry]] = {}
        for entry in item.entries:
            by_criterion.setdefault(entry.criterion, []).append(entry)
        for criterion, entries in by_criterion.items():
            verdict = entries[0].verdict
            if verdict:
                lines.append(f"- `{criterion}`, judge score: {_shown(verdict)}. {verdict.rationale}")
            lines += [f"  - {WHY[e.reason]}: {e.detail}" for e in entries]
        lines.append("")
    return lines


# --- Summary


def summary_lines(judgment: JudgmentRun, found: Comparison, queue: list[QueueItem]) -> list[str]:
    verdicts = [
        (found.results[c.case_key], v)
        for c in judgment.cases
        for v in c.verdicts
        if v.status != "not_applicable"
    ]
    scored = [v for _, v in verdicts if v.status == "scored"]
    skipped = sum(c.skipped is not None for c in judgment.cases)
    entries = [e for item in queue for e in item.entries]
    share = f" ({len(scored) / len(verdicts):.0%})" if verdicts else ""
    lines = [
        *markdown_table(
            ["Answers", "Not judged", "Valid scores", "Answers to review", "Points to decide"],
            [[len(judgment.cases), skipped, f"{len(scored)} of {len(verdicts)}{share}", len(queue),
              len(entries)]],
        )
    ]  # fmt: skip
    rows = []
    for criterion in get_args(Criterion):
        mine = [v for _, v in verdicts if v.criterion == criterion]
        scores = Counter(v.score for v in mine)
        if mine:
            rows.append([f"`{criterion}`", scores[0], scores[1], scores[2], scores[None]])
    lines += markdown_table(["Judge scores", "0", "1", "2", "No valid score"], rows)
    kinds: dict[str, dict[str, set]] = {}
    for case in judgment.cases:
        for v in case.verdicts:
            status = check_status(found.results[case.case_key], judgment.target, v.criterion)
            for f in v.findings:
                known = kinds.setdefault(f.mistake, {"cases": set(), "confirmed": set()})
                known["cases"].add(case.case_key)
                if status == "fail":
                    known["confirmed"].add(case.case_key)
    if kinds:
        lines += markdown_table(
            ["Flaw found by the judge", "Answers", "A check about it also failed"],
            [[f"`{kind}`", ", ".join(sorted(k["cases"])), ", ".join(sorted(k["confirmed"])) or "none"]
             for kind, k in sorted(kinds.items(), key=lambda i: (-len(i[1]["cases"]), i[0]))],
        )  # fmt: skip
    elif scored and all(v.score == 2 for v in scored):
        lines += ["The judge found no flaws. That does not prove that every answer is right.", ""]
    reasons = Counter(e.reason for e in entries)
    if reasons:
        lines += markdown_table(
            ["Why a person is needed", "Points"], [[WHY[r], n] for r, n in reasons.most_common()]
        )
    return lines
