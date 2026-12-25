"""Where human scores are kept.

reviewer-<id>.json holds the first score a person gave each case and is never changed
by a correction. reviewer-<id>.revisions.jsonl holds the corrections, one per line,
and is only ever appended to. The latest scores are the first ones plus every revision.
"""

import os
from dataclasses import dataclass
from pathlib import Path

from app.reviewers import Reviewer
from app.schemas.evaluation import CriterionScore, EvaluationRun, Judgment, ReviewFile, Revision


class ReviewError(ValueError):
    """The saved scores cannot be used as they are."""


@dataclass(frozen=True)
class SavedReview:
    original: ReviewFile
    revisions: list[Revision]
    latest: ReviewFile  # what reports must use

    def judgment(self, case_key: str, target: str) -> Judgment | None:
        return _find(self.latest, case_key, target)

    def history(self, case_key: str, target: str) -> list[Revision]:
        return [r for r in self.revisions if (r.case_key, r.target) == (case_key, target)]


def review_path(run_dir: Path, reviewer: Reviewer) -> Path:
    return run_dir / "reviews" / f"reviewer-{reviewer.id}.json"


def revisions_path(path: Path) -> Path:
    return path.with_suffix(".revisions.jsonl")


def _find(review: ReviewFile, case_key: str, target: str) -> Judgment | None:
    return next(
        (j for j in review.judgments if (j.case_key, j.target) == (case_key, target)), None
    )


def _check_judgments(review: ReviewFile, run: EvaluationRun, criteria: dict[str, list[str]]) -> None:
    outputs = {r.output.case_key: r.output.output_sha256 for r in run.results}
    seen = set()
    for judgment in review.judgments:
        name = f"{review.reviewer}'s scores for {judgment.case_key}"
        if (judgment.case_key, judgment.target) in seen:
            raise ReviewError(f"{name} appear twice")
        seen.add((judgment.case_key, judgment.target))
        if judgment.case_key not in outputs:
            raise ReviewError(f"{name} are for a case that is not in this run")
        if judgment.output_sha256 != outputs[judgment.case_key]:
            raise ReviewError(f"{name} are for a different response")
        if [s.criterion for s in judgment.scores] != criteria[judgment.case_key]:
            raise ReviewError(f"{name} do not match the criteria of the case")


def _apply(review: ReviewFile, revision: Revision) -> None:
    """Apply one revision in place. Its previous values must be the current ones."""
    name = f"revision {revision.revision} of {revision.case_key}"
    if (revision.run_id, revision.reviewer) != (review.run_id, review.reviewer):
        raise ReviewError(f"{name} belongs to another reviewer or run")
    judgment = _find(review, revision.case_key, revision.target)
    if judgment is None or judgment.output_sha256 != revision.output_sha256:
        raise ReviewError(f"{name} does not match any scored response")
    scores = {score.criterion: score for score in judgment.scores}
    for change in revision.changes:
        if scores.get(change.previous.criterion) != change.previous:
            raise ReviewError(f"{name} does not follow from the scores before it")
        scores[change.new.criterion] = change.new
    judgment.scores = list(scores.values())
    judgment.scored_at = revision.revised_at


def load_saved(path: Path, run: EvaluationRun, criteria: dict[str, list[str]]) -> SavedReview:
    """Read and validate one person's scores. Criteria are listed per case."""
    original = ReviewFile.model_validate_json(path.read_text(encoding="utf-8"))
    if original.run_id != run.run_id:
        raise ReviewError(f"{path.name} belongs to another run")
    _check_judgments(original, run, criteria)
    latest, revisions = original.model_copy(deep=True), []
    log = revisions_path(path)
    text = log.read_text(encoding="utf-8") if log.is_file() else ""
    if text and not text.endswith("\n"):
        raise ReviewError(f"{log.name}: the last line is damaged")  # the next one would join it
    lines = text.splitlines()
    for number, line in enumerate(lines, start=1):
        try:
            revision = Revision.model_validate_json(line)
        except ValueError as error:
            raise ReviewError(f"{log.name}, line {number} is damaged") from error
        earlier = [
            r
            for r in revisions
            if (r.case_key, r.target) == (revision.case_key, revision.target)
        ]
        if revision.revision != len(earlier) + 1:
            raise ReviewError(f"{log.name}, line {number}: a revision is missing or repeated")
        _apply(latest, revision)
        revisions.append(revision)
    return SavedReview(original, revisions, latest)


def load_own(
    run_dir: Path, run: EvaluationRun, criteria: dict[str, list[str]], reviewer: Reviewer
) -> SavedReview:
    """The scores of the person who holds the token, empty if there are none."""
    path = review_path(run_dir, reviewer)
    if not path.is_file():
        empty = ReviewFile(
            run_id=run.run_id, rubric_version=run.dataset.rubric_version, reviewer=reviewer.name
        )
        return SavedReview(empty, [], empty)
    saved = load_saved(path, run, criteria)
    if saved.original.reviewer != reviewer.name:
        raise ReviewError(f"{path.name} belongs to {saved.original.reviewer}")
    return saved


def load_all(run_dir: Path, run: EvaluationRun, criteria: dict[str, list[str]]) -> list[SavedReview]:
    paths = sorted((run_dir / "reviews").glob("reviewer-*.json"))
    return [load_saved(path, run, criteria) for path in paths]


def add_judgment(
    run_dir: Path, reviewer: Reviewer, original: ReviewFile, judgment: Judgment
) -> None:
    """Save the first score of a case. An existing one can only be revised."""
    if _find(original, judgment.case_key, judgment.target):
        raise ReviewError(f"{judgment.case_key} is already scored")
    original.judgments.append(judgment)
    path = review_path(run_dir, reviewer)
    path.parent.mkdir(exist_ok=True)
    draft = path.with_suffix(".tmp")
    draft.write_text(original.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    draft.replace(path)  # an interrupted save never damages earlier scores


def changed_scores(before: list[CriterionScore], after: list[CriterionScore]) -> list[dict]:
    old = {score.criterion: score for score in before}
    return [
        {"previous": old[score.criterion], "new": score}
        for score in after
        if score != old[score.criterion]
    ]


def append_revision(
    run_dir: Path,
    run: EvaluationRun,
    criteria: dict[str, list[str]],
    reviewer: Reviewer,
    revision: Revision,
) -> None:
    """Add one line to the history, after checking it against what is saved right now."""
    current = load_own(run_dir, run, criteria, reviewer)
    if revision.revision != len(current.history(revision.case_key, revision.target)) + 1:
        raise ReviewError("these scores were changed meanwhile; nothing was saved, start again")
    _apply(current.latest.model_copy(deep=True), revision)
    path = revisions_path(review_path(run_dir, reviewer))
    with path.open("a", encoding="utf-8", newline="\n") as log:
        log.write(revision.model_dump_json() + "\n")
        log.flush()
        os.fsync(log.fileno())
