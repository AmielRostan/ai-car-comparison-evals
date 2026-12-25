"""Compares the judge with people and with the automatic checks.

Nobody is taken as the truth: human scores are provisional and the judge makes mistakes.
"""

from collections import Counter
from dataclasses import dataclass
from typing import get_args

from app.evaluation.review_store import SavedReview
from app.schemas.evaluation import CaseResult, CheckResult, CriterionScore, EvaluationRun
from app.schemas.golden import Criterion
from app.schemas.judging import JudgmentRun, Verdict

LAYERS = {"final": "final", "model": "model_shown", "draft": "model_draft"}
# Which criteria each automatic check speaks about.
CHECKS_FOR: dict[Criterion, tuple[str, ...]] = {
    "factual_accuracy": ("values",),
    "groundedness": ("citations", "values"),
    "variant_specificity": ("attribution",),
    "completeness": ("completeness", "behavior"),
    "uncertainty_handling": ("behavior",),
}


@dataclass(frozen=True)
class Pair:
    """One criterion scored by a person and by the judge."""

    case_key: str
    reviewer: str
    human: CriterionScore
    judge: Verdict

    @property
    def comparable(self) -> bool:
        return self.human.score is not None and self.judge.status == "scored"

    @property
    def gap(self) -> int | None:
        """Judge minus human."""
        return self.judge.score - self.human.score if self.comparable else None

    @property
    def one_says_not_applicable(self) -> bool:
        return self.judge.status != "failed" and (
            (self.human.score is None) != (self.judge.status == "not_applicable")
        )

    @property
    def serious(self) -> bool:
        """Opposite ends, or one of them says that the criterion does not apply."""
        return self.one_says_not_applicable or abs(self.gap or 0) == 2


def pair_up(judgment: JudgmentRun, reviews: list[SavedReview]) -> list[Pair]:
    pairs = []
    for case in judgment.cases:
        verdicts = {v.criterion: v for v in case.verdicts}
        for review in reviews:
            scored = review.judgment(case.case_key, judgment.target)
            if scored and scored.output_sha256 == case.output_sha256:
                pairs += [
                    Pair(case.case_key, review.latest.reviewer, score, verdicts[score.criterion])
                    for score in scored.scores
                    if score.criterion in verdicts
                ]
    return pairs


@dataclass(frozen=True)
class Agreement:
    pairs: int
    equal: int
    outcomes: dict[tuple[int, int], int]  # (human, judge): how often
    serious: int
    unscored: int  # the judge gave no valid score
    kappa: float | None  # None if it says nothing, such as when all human scores are equal


def weighted_kappa(scores: list[tuple[int, int]]) -> float | None:
    """Linear weights. Undefined unless both sides used at least two different scores."""
    if len({h for h, _ in scores}) < 2 or len({j for _, j in scores}) < 2:
        return None
    human, judge = Counter(h for h, _ in scores), Counter(j for _, j in scores)
    observed = sum(abs(h - j) for h, j in scores) / len(scores)
    expected = sum(abs(h - j) * human[h] * judge[j] for h in human for j in judge) / len(scores) ** 2
    return 1 - observed / expected


def agreement(pairs: list[Pair]) -> Agreement:
    scores = [(p.human.score, p.judge.score) for p in pairs if p.comparable]
    return Agreement(
        pairs=len(scores),
        equal=sum(h == j for h, j in scores),
        outcomes=dict(sorted(Counter(scores).items())),
        serious=sum(p.serious for p in pairs),
        unscored=sum(p.judge.status == "failed" for p in pairs),
        kappa=weighted_kappa(scores),
    )


def explains_nothing(rationale: str) -> bool:
    """'si' or 'todo correcto' cannot be checked by anybody else."""
    return len(rationale.split()) < 4 and not any(c.isdigit() for c in rationale)


# --- Automatic checks


def _checks(result: CaseResult, target: str, criterion: Criterion) -> dict[str, CheckResult]:
    """The checks that speak about a criterion."""
    grading, names = result.grading, CHECKS_FOR.get(criterion, ())
    if grading is None:
        return {}
    checks = {n: c for n, c in grading.layers[LAYERS[target]].items() if n in names}
    if "behavior" in names and target == "final":
        b = grading.behavior
        problems = [f"expected {b.expected}, observed {b.observed}"] if b.status == "fail" else []
        checks["behavior"] = CheckResult(status=b.status, problems=problems)
    return checks


def failed_checks(result: CaseResult, target: str, criterion: Criterion) -> dict[str, list[str]]:
    """Failed checks about a criterion, with what they found."""
    checks = _checks(result, target, criterion).items()
    return {name: check.problems for name, check in checks if check.status == "fail"}


def check_status(result: CaseResult, target: str, criterion: Criterion) -> str | None:
    """'pass' or 'fail' of the checks about a criterion, None if none applies."""
    statuses = {c.status for c in _checks(result, target, criterion).values()} - {"not_applicable"}
    return "fail" if "fail" in statuses else "pass" if statuses else None


def doubts_about_human(pair: Pair, result: CaseResult, target: str) -> list[str]:
    """Reasons to look at a human score again. They do not prove that it is wrong."""
    doubts, score = [], pair.human.score
    if score is None:
        return ["marked as not applicable, but the case uses this criterion"]
    if score == 2 and check_status(result, target, pair.human.criterion) == "fail":
        doubts.append("an automatic check about this criterion failed")
    if pair.gap is not None and pair.gap < 0:
        doubts.append(f"the judge gave {pair.judge.score}: {pair.judge.flaw}")
    return doubts


@dataclass(frozen=True)
class Comparison:
    pairs: list[Pair]
    results: dict[str, CaseResult]

    def by_criterion(self) -> dict[Criterion, list[Pair]]:
        return {
            c: found
            for c in get_args(Criterion)
            if (found := [p for p in self.pairs if p.human.criterion == c])
        }


def compare(run: EvaluationRun, judgment: JudgmentRun, reviews: list[SavedReview]) -> Comparison:
    return Comparison(pair_up(judgment, reviews), {r.output.case_key: r for r in run.results})
