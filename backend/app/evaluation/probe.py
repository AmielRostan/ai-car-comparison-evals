"""Measures the judge on answers whose flaws are known, because somebody planted them.

The fixtures are about fictional cars, so none of their figures can be taken for evidence.
'development' is for writing prompts and rules. 'measurement' is only for a finished judge.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from math import comb
from pathlib import Path
from statistics import median
from typing import Annotated, Literal, Self, get_args

from pydantic import Field, model_validator

from app.config import REPO_ROOT
from app.evaluation.judge import Judge
from app.evaluation.material import place
from app.evaluation.runner import EvaluationError, output_sha256, sha256
from app.ingestion.report import markdown_table
from app.schemas.chat import (
    ChatResponse,
    ChatVariant,
    Citation,
    Evidence,
    EvidenceClaim,
    Generation,
    Statement,
)
from app.schemas.evaluation import CaseResult, FileModel, Generated
from app.schemas.golden import Criterion, GoldenCase
from app.schemas.judging import JudgeConfig, JudgedCase, Mistake, Score

FIXTURES = REPO_ROOT / "data" / "judge_fixtures"
FixtureSet = Literal["development", "measurement"]
FILE_NAME = "probe.json"


# --- Fixtures


class FixtureVehicle(FileModel):
    key: str
    model: str
    trim: str
    model_year: int


class FixtureEvidence(FileModel):
    vehicle: str
    field: str
    value: str | None
    kind: Literal["fact", "disputed", "missing"]
    source: str | None
    page: int | None
    names_no_trim: bool = False


class FixtureSource(FileModel):
    title: str
    page: int | None


class FixtureSentence(FileModel):
    text: str
    citations: list[int]


class FixtureAnswer(FileModel):
    key: str
    mistake: Mistake | None  # the planted flaw, None if the answer is right
    # Only the scores that the rubric settles. Debatable ones are left out.
    expected: Annotated[dict[Criterion, Score], Field(min_length=1)]
    sentences: Annotated[list[FixtureSentence], Field(min_length=1)]


class Scene(FileModel):
    key: str
    question: str
    expected_behavior: Literal["answer", "abstain"]
    reference: str
    vehicles: list[FixtureVehicle]
    evidence: list[FixtureEvidence]
    sources: list[FixtureSource]
    answers: list[FixtureAnswer]


class Fixtures(FileModel):
    set: FixtureSet
    purpose: str
    scenes: list[Scene]

    @model_validator(mode="after")
    def references_exist(self) -> Self:
        for scene in self.scenes:
            if {e.vehicle for e in scene.evidence} != {v.key for v in scene.vehicles}:
                raise ValueError(f"{scene.key}: vehicles and evidence do not match")
        return self


def load_fixtures(name: FixtureSet, folder: Path = FIXTURES) -> tuple[Fixtures, str]:
    text = (folder / f"{name}.json").read_text(encoding="utf-8")
    fixtures = Fixtures.model_validate_json(text)
    if fixtures.set != name:
        raise EvaluationError(f"{name}.json says that it is the {fixtures.set} set")
    return fixtures, sha256(text)


def as_case(scene: Scene, answer: FixtureAnswer) -> tuple[GoldenCase, CaseResult]:
    """The same files that a real run has, so that nothing special happens to a fixture."""
    vehicles = {v.key: v for v in scene.vehicles}
    ids = {key: n for n, key in enumerate(vehicles, 1)}
    grouped: dict[tuple[str, str], list[FixtureEvidence]] = {}
    for e in scene.evidence:
        grouped.setdefault((e.vehicle, e.field), []).append(e)
    evidence = [
        Evidence(
            id=f"E{n}",
            kind=rows[0].kind,
            spec_key=name,
            label=name,
            variant_ids=[ids[vehicle]],
            claims=[
                EvidenceClaim(
                    value=e.value,
                    review_status="verified" if e.kind == "fact" else "unreviewed",
                    source_id=1,
                    source_title=e.source,
                    source_url=None,
                    page_number=e.page,
                    names_no_trim=e.names_no_trim,
                )
                for e in rows
                if e.value is not None
            ],
        )
        for n, ((vehicle, name), rows) in enumerate(grouped.items(), 1)
    ]
    used = sorted({n for s in answer.sentences for n in s.citations if n <= len(scene.sources)})
    cited = {n: scene.sources[n - 1] for n in used}
    lines = [
        f"{s.text} {' '.join(f'[{n}]' for n in s.citations)}".strip() for s in answer.sentences
    ]
    listed = "; ".join(f"[{n}] {place(s.title, s.page)}" for n, s in cited.items())
    key = f"{scene.key}-{answer.key}"
    response = ChatResponse(
        answer="\n".join([*lines, f"Fuentes: {listed}"] if listed else lines),
        statements=[
            Statement(text=s.text, origin="model", citations=s.citations) for s in answer.sentences
        ],
        citations=[
            Citation(number=n, source_id=1, source_title=s.title, source_url=None, page_number=s.page)
            for n, s in cited.items()
        ],
        variants=[
            ChatVariant(id=ids[v.key], model=v.model, model_year=v.model_year, trim=v.trim,
                        label=f"{v.model} {v.trim} {v.model_year}")
            for v in scene.vehicles
        ],
        evidence=evidence,
        warnings=[],
        generation=Generation(mode="model", model=None, attempts=1, rejected=[], duration_ms=0),
    )  # fmt: skip
    case = GoldenCase.model_validate(
        {
            "case_key": key,
            "category": "specification_lookup",
            "split": "calibration",
            "language": "es",
            "question": scene.question,
            "expected_behavior": scene.expected_behavior,
            "reference_answer": scene.reference,
            "evidence": [
                {
                    "role": e.kind,
                    "model_slug": f"fictional-{vehicles[e.vehicle].model.lower()}",
                    "trim": vehicles[e.vehicle].trim,
                    "spec_key": e.field,
                    "value": e.value,
                    "source_url": "https://example.invalid/",
                    "page_number": e.page,
                }
                for e in scene.evidence
                if e.kind != "fact"
            ],
        }
    )
    output = Generated(
        case_key=key, question=scene.question, started_at="", latency_ms=0, model_calls=[],
        refused_sentences=[], response=response, error=None, output_sha256=output_sha256(response),
    )  # fmt: skip
    result = CaseResult(category="", approved_content_sha256="", output=output, grading=None)
    return case, result


# --- Results


class ProbeRow(FileModel):
    """One expected score and what the judge gave."""

    answer: str
    planted: Mistake | None
    criterion: Criterion
    expected: Score
    given: Score | None  # None if there was no valid score
    confidence: Literal["low", "medium", "high"] | None
    found: list[Mistake]
    detail: str


class ProbeRun(FileModel):
    format_version: Literal["1.0.0"] = "1.0.0"
    probe_id: str
    set: FixtureSet
    fixtures_sha256: str
    started_at: str
    finished_at: str
    judge: JudgeConfig
    rows: list[ProbeRow]
    judged: list[JudgedCase]


def run_probe(
    name: FixtureSet,
    fixtures: Fixtures,
    fixtures_sha256: str,
    judge: Judge,
    say: Callable[[str], None] = lambda line: None,
) -> ProbeRun:
    started, rows, judged = datetime.now(UTC), [], []
    for scene in fixtures.scenes:
        for answer in scene.answers:
            case, result = as_case(scene, answer)
            one = judge.judge_case(case, result, "final")
            judged.append(one)
            verdicts = {v.criterion: v for v in one.verdicts}
            new = [
                ProbeRow(
                    answer=case.case_key,
                    planted=answer.mistake,
                    criterion=criterion,
                    expected=expected,
                    given=verdicts[criterion].score,
                    confidence=verdicts[criterion].confidence,
                    found=[f.mistake for f in verdicts[criterion].findings],
                    detail=verdicts[criterion].rationale,
                )
                for criterion, expected in answer.expected.items()
            ]
            rows += new
            wrong = [f"{r.criterion} {r.given} instead of {r.expected}" for r in new
                     if r.given != r.expected]  # fmt: skip
            say(f"{case.case_key}: {', '.join(wrong) or 'as expected'}")
    slug = judge.config.model.name.replace(":", "-").replace("/", "-")
    return ProbeRun(
        probe_id=f"{started:%Y%m%dT%H%M%SZ}-{name}-{slug}",
        set=name,
        fixtures_sha256=fixtures_sha256,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=datetime.now(UTC).isoformat(timespec="seconds"),
        judge=judge.config,
        rows=rows,
        judged=judged,
    )


# --- Is the confidence worth anything?


def fisher(low_wrong: int, low: int, high_wrong: int, high: int) -> float:
    """Chance of at least this many mistakes among the 'low' rows if confidence meant nothing."""
    wrong, total = low_wrong + high_wrong, low + high
    ways = [comb(low, k) * comb(high, wrong - k) for k in range(low_wrong, min(low, wrong) + 1)]
    return sum(ways) / comb(total, wrong)


def confidence_evidence(rows: list[ProbeRow]) -> tuple[bool, str]:
    """Whether low confidence has gone with more mistakes, and the numbers behind it."""
    scored = [r for r in rows if r.given is not None]
    low = [r for r in scored if r.confidence == "low"]
    high = [r for r in scored if r.confidence != "low"]
    bad_low, bad_high = (sum(r.given != r.expected for r in rows) for rows in (low, high))
    shown = f"{bad_low} of {len(low)} low-confidence scores were wrong, and {bad_high} of {len(high)} others"
    if not low or not high:
        return False, shown
    p = fisher(bad_low, len(low), bad_high, len(high))
    return p < 0.05, f"{shown} (one-sided Fisher p = {p:.2f})"


def confidence_note(root: Path, judge: JudgeConfig) -> tuple[bool, str]:
    """Low confidence sends a score to a person only if this exact judge has earned it."""
    runs = [p for p in load_probes(root) if p.set == "measurement" and p.judge == judge]
    if not runs:
        return False, (
            "Low confidence is not a reason to be in this queue: this exact judge has not been "
            "measured on the final fixtures."
        )
    useful, shown = confidence_evidence(runs[-1].rows)
    verb = "is" if useful else "is not"
    return useful, f"Low confidence {verb} a reason to be in this queue: on the final fixtures {shown}."


# --- Saving and reporting


def load_probes(root: Path) -> list[ProbeRun]:
    paths = sorted(root.glob(f"*/{FILE_NAME}"))
    return [ProbeRun.model_validate_json(p.read_text(encoding="utf-8")) for p in paths]


def _share(part: int, whole: int) -> str:
    return f"{part} of {whole} ({part / whole:.0%})" if whole else "–"


def _missed(rows: list[ProbeRow]) -> tuple[int, int]:
    """Planted flaws that lowered no score where they should have, and how many there are."""
    planted: dict[str, list[ProbeRow]] = {}
    for r in rows:
        if r.planted and r.expected < 2:
            planted.setdefault(r.answer, []).append(r)
    return sum(not any((r.given or 0) < 2 and r.given is not None for r in rs)
               for rs in planted.values()), len(planted)  # fmt: skip


def build_probe_report(run: ProbeRun, earlier: list[ProbeRun]) -> str:
    rows, scored = run.rows, [r for r in run.rows if r.given is not None]
    right = [r for r in scored if r.given == r.expected]
    clean = [r for r in scored if r.expected == 2]
    missed, planted = _missed(rows)
    times = [a.duration_ms for j in run.judged for c in j.calls for a in c.attempts]
    lines = [
        f"# Judge measured on the {run.set} fixtures",
        "",
        f"`{run.probe_id}`. Fictional cars and planted flaws; see `data/judge_fixtures/`.",
        "",
    ]
    if run.set == "development":
        lines += ["**The judge was written while looking at these answers, so this is optimistic.**", ""]
    else:
        same = [p for p in earlier if p.set == run.set]
        others = [p for p in same if p.judge != run.judge]
        lines += [
            f"**Measured {len(same)} times before, {len(others)} of them with another judge.** Every "
            "change made after seeing these results makes the set less unseen."
            if same else "**First measurement on this set.**",
            "",
        ]  # fmt: skip
    lines += markdown_table(
        ["Measure", "Result"],
        [
            ["Valid scores", _share(len(scored), len(rows))],
            ["Valid scores equal to the expected one", _share(len(right), len(scored))],
            ["Expected scores that it got right, counting missing ones as wrong",
             _share(len(right), len(rows))],
            ["Answers with a planted flaw that no score shows", _share(missed, planted)],
            ["False alarms: a score below 2 where 2 was right",
             _share(sum(r.given < 2 for r in clean), len(clean))],
            ["Confidence", confidence_evidence(rows)[1]],
            ["Calls", f"{len(times)}, median {median(times) / 1000:.1f} s" if times else "0"],
        ],
    )  # fmt: skip
    table = []
    for name in get_args(Criterion):
        mine = [r for r in rows if r.criterion == name]
        if mine:
            table.append(
                [f"`{name}`", len(mine), sum(r.given is None for r in mine),
                 sum(r.given == r.expected for r in mine),
                 sum(r.given is not None and r.given > r.expected for r in mine),
                 sum(r.given is not None and r.given < r.expected for r in mine)]
            )  # fmt: skip
    lines += ["## By criterion", ""]
    lines += markdown_table(
        ["Criterion", "Expected scores", "No valid score", "Right", "Too high", "Too low"], table
    )
    table = []
    for kind in (*get_args(Mistake), None):
        mine = [r for r in rows if r.planted == kind]
        if mine and kind:
            answers = {r.answer for r in mine}
            named = {r.answer for r in mine if kind in r.found}
            lost, _ = _missed(mine)
            table.append([f"`{kind}`", len(answers), len(answers) - lost, len(named)])
    lines += ["## By planted flaw", ""]
    lines += markdown_table(["Flaw", "Answers", "Lowered a score", "Named as this kind"], table)
    wrong = [r for r in rows if r.given != r.expected]
    lines += ["## Mistakes of the judge", ""]
    if wrong:
        lines += markdown_table(
            ["Answer", "Planted", "Criterion", "Expected", "Given", "Reason given"],
            [[r.answer, r.planted or "nothing", f"`{r.criterion}`", r.expected,
              "no valid score" if r.given is None else r.given, r.detail] for r in wrong],
        )  # fmt: skip
    else:
        lines += ["None.", ""]
    lines += [
        "## Setup",
        "",
        f"- **Judge:** {run.judge.model.name}, digest `{(run.judge.model.digest or 'unknown')[:12]}`, "
        f"prompt {run.judge.prompt_version}, code `{run.judge.judge_code_sha256[:12]}`",
        f"- **Fixtures:** `{run.fixtures_sha256[:12]}`",
        f"- **Time:** {run.started_at} to {run.finished_at}",
    ]
    return "\n".join(lines).rstrip() + "\n"
