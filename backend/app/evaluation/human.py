"""Scoring by a person, in the terminal, with the rubric."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.evaluation.review_store import (
    ReviewError,
    SavedReview,
    add_judgment,
    append_revision,
    changed_scores,
    load_own,
)
from app.reviewers import Reviewer
from app.schemas.evaluation import CaseResult, CriterionScore, EvaluationRun, Judgment, Revision
from app.schemas.golden import CaseCriterion, GoldenCase

Ask = Callable[[str], str]
Say = Callable[[str], None]


class Stop(Exception):
    """The reviewer wants to leave. Finished cases are already saved."""


def parse_rubric(text: str) -> tuple[str, dict[str, list[str]]]:
    """Return the version, and the meaning of 0, 1 and 2 for each criterion."""
    version = re.search(r"^Version (\d+\.\d+\.\d+)", text, re.MULTILINE)
    rows = re.findall(r"^\| `(\w+)` \| (.+?) \| (.+?) \| (.+?) \|$", text, re.MULTILINE)
    if not version or not rows:
        raise ValueError("the rubric has no version or no table of criteria")
    return version[1], {name: levels for name, *levels in rows}


def visible_text(result: CaseResult, target: str) -> str | None:
    """What is being scored; None if there is nothing to score."""
    response = result.output.response
    if response is None:
        return None
    if target == "final":
        return response.answer
    pages = {
        c.number: f"[{c.source_title}, page {c.page_number}]" for c in response.citations
    }
    return "\n".join(
        f"{s.text} {' '.join(pages[n] for n in s.citations)}"
        for s in response.statements
        if s.origin == "model"
    ) or None


def _ask_score(item: CaseCriterion, levels: list[str], ask: Ask, say: Say) -> CriterionScore:
    say(f"\n{item.criterion}: {item.expectation}")
    for value, meaning in enumerate(levels):
        say(f"  {value} = {meaning}")
    while (answer := ask("Score 0, 1, 2, n (not applicable) or q (quit): ").strip().lower()) not in (
        "0", "1", "2", "n",
    ):  # fmt: skip
        if answer == "q":
            raise Stop
        say("Type 0, 1, 2, n or q.")
    while not (rationale := ask("Why? ").strip()):
        say("The rubric asks for a written reason.")
    return CriterionScore(
        criterion=item.criterion,
        score=None if answer == "n" else int(answer),
        rationale=rationale,
    )


def _show_case(result: CaseResult, case: GoldenCase, target: str, say: Say) -> None:
    say(f"\n=== {case.case_key} ({'final answer' if target == 'final' else 'model sentences only'})")
    say(f"Question: {case.question}\n\nResponse to score:\n{visible_text(result, target)}")
    say(f"\nExpected behavior: {case.expected_behavior}\nReference answer: {case.reference_answer}")
    say("Evidence:")
    for e in case.evidence:
        page = f", page {e.page_number}" if e.page_number else ""
        say(f"  {e.role}: {e.model_slug} {e.trim}, {e.spec_key} = {e.value or '-'}{page}")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def criteria_of(cases: list[GoldenCase]) -> dict[str, list[str]]:
    return {case.case_key: [c.criterion for c in case.criteria] for case in cases}


def show_score(score: CriterionScore) -> str:
    return f"{'n' if score.score is None else score.score} ({score.rationale})"


@dataclass(frozen=True)
class Session:
    """One reviewer working on one target of one run."""

    run_dir: Path
    run: EvaluationRun
    cases: list[GoldenCase]
    rubric: dict[str, list[str]]
    reviewer: Reviewer
    target: str
    ask: Ask
    say: Say

    def load(self) -> SavedReview:
        return load_own(self.run_dir, self.run, criteria_of(self.cases), self.reviewer)

    def _score_all(self, result: CaseResult, case: GoldenCase) -> list[CriterionScore]:
        _show_case(result, case, self.target, self.say)
        return [
            _ask_score(item, self.rubric[item.criterion], self.ask, self.say)
            for item in case.criteria
        ]

    def _revise(
        self, saved: SavedReview, judgment: Judgment, scores: list[CriterionScore], reason: str
    ) -> bool:
        changes = changed_scores(judgment.scores, scores)
        if not changes:
            return False
        revision = Revision(
            run_id=self.run.run_id,
            reviewer=self.reviewer.name,
            case_key=judgment.case_key,
            target=judgment.target,
            output_sha256=judgment.output_sha256,
            revision=len(saved.history(judgment.case_key, judgment.target)) + 1,
            revised_at=_now(),
            reason=reason,
            changes=changes,
        )
        append_revision(
            self.run_dir, self.run, criteria_of(self.cases), self.reviewer, revision
        )
        return True

    def review(self, redo: list[str]) -> int:
        """Score every case not scored yet, plus those in redo. Return how many were scored."""
        by_key = {case.case_key: case for case in self.cases}
        scored = 0
        try:
            for result in self.run.results:
                case = by_key[result.output.case_key]
                saved = self.load()
                earlier = saved.judgment(case.case_key, self.target)
                if (earlier and case.case_key not in redo) or not visible_text(result, self.target):
                    continue
                scores = self._score_all(result, case)
                if earlier:
                    self._revise(saved, earlier, scores, "Scored again with review --redo")
                else:
                    judgment = Judgment(
                        case_key=case.case_key,
                        target=self.target,
                        output_sha256=result.output.output_sha256,
                        scored_at=_now(),
                        scores=scores,
                    )
                    add_judgment(self.run_dir, self.reviewer, saved.original, judgment)
                scored += 1
        except (Stop, EOFError):
            self.say("Stopped. Finished cases are saved.")
        return scored

    def edit(self, case_key: str, only: list[str]) -> bool:
        """Correct some scores of one scored case. Return whether anything was saved."""
        case = next((c for c in self.cases if c.case_key == case_key), None)
        if case is None:
            raise ReviewError(f"{case_key} is not in run {self.run.run_id}")
        names = [c.criterion for c in case.criteria]
        if unknown := [name for name in only if name not in names]:
            raise ReviewError(
                f"{case_key} does not use {', '.join(unknown)}. Its criteria: {', '.join(names)}"
            )
        saved = self.load()
        judgment = saved.judgment(case_key, self.target)
        if judgment is None:
            raise ReviewError(
                f"{self.reviewer.name} has not scored {case_key} ({self.target}) yet; use review"
            )
        result = next(r for r in self.run.results if r.output.case_key == case_key)
        _show_case(result, case, self.target, self.say)
        self._show_history(saved, judgment)
        try:
            scores = [
                self._edit_score(item, old) if not only or item.criterion in only else old
                for item, old in zip(case.criteria, judgment.scores, strict=True)
            ]
            changes = changed_scores(judgment.scores, scores)
            if not changes:
                self.say("\nNo changes. Nothing was saved.")
                return False
            self.say("\nChanges:")
            for change in changes:
                self.say(f"  {change['new'].criterion}:")
                self.say(f"    before: {show_score(change['previous'])}")
                self.say(f"    after:  {show_score(change['new'])}")
            while not (reason := self.ask("Reason for this correction: ").strip()):
                self.say("The history needs a reason.")
            if self.ask("Save? (y/n): ").strip().lower() not in ("y", "yes"):
                raise Stop
        except (Stop, EOFError):
            self.say("\nCancelled. Nothing was saved.")
            return False
        return self._revise(saved, judgment, scores, reason)

    def _show_history(self, saved: SavedReview, judgment: Judgment) -> None:
        self.say(f"\nCurrent scores by {self.reviewer.name}, from {judgment.scored_at}:")
        for score in judgment.scores:
            self.say(f"  {score.criterion}: {show_score(score)}")
        for revision in saved.history(judgment.case_key, judgment.target):
            self.say(f"Revision {revision.revision}, {revision.revised_at}: {revision.reason}")
            for change in revision.changes:
                self.say(
                    f"  {change.new.criterion}: {show_score(change.previous)}"
                    f" -> {show_score(change.new)}"
                )

    def _edit_score(self, item: CaseCriterion, old: CriterionScore) -> CriterionScore:
        self.say(f"\n{item.criterion}: {item.expectation}")
        for value, meaning in enumerate(self.rubric[item.criterion]):
            self.say(f"  {value} = {meaning}")
        self.say(f"  Current: {show_score(old)}")
        prompt = "New score 0, 1, 2, n (not applicable), Enter to keep, or q (cancel): "
        while (answer := self.ask(prompt).strip().lower()) not in ("", "0", "1", "2", "n"):
            if answer == "q":
                raise Stop
            self.say("Type 0, 1, 2, n, q, or only Enter.")
        if not answer:
            return old
        score = None if answer == "n" else int(answer)
        # The old explanation cannot justify a different score.
        same = score == old.score
        while not (rationale := self.ask(f"Why?{' (Enter to keep)' if same else ''} ").strip()):
            if same:
                return old
            self.say("A new score needs a new reason.")
        return CriterionScore(criterion=item.criterion, score=score, rationale=rationale)
