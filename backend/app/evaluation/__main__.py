"""Command line entry point: python -m app.evaluation"""

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import get_args

from pydantic import ValidationError

from app.chat.ollama import LanguageModel, OllamaClient
from app.config import (
    REPO_ROOT,
    get_db_path,
    get_judge_settings,
    get_ollama_settings,
    get_traces_path,
)
from app.evaluation.human import Session, criteria_of, parse_rubric
from app.evaluation.comparison import compare
from app.evaluation.judge import Judge, JudgeModel, OllamaJudge, enforces_schemas
from app.evaluation.judge_report import build_judge_report
from app.evaluation.judgments import (
    FILE_NAME,
    describe_judge,
    find_judgment,
    judge_config,
    judge_run,
    load_judgment,
    reusable_calls,
    save_judgment,
)
from app.evaluation.probe import FILE_NAME as PROBE_FILE
from app.evaluation.probe import (
    FixtureSet,
    build_probe_report,
    confidence_note,
    load_fixtures,
    load_probes,
    run_probe,
)
from app.evaluation.review_queue import QueueItem, Reason, build_queue, queue_lines, summary_lines
from app.evaluation.report import build_human_report, build_report
from app.evaluation.review_store import SavedReview, load_all
from app.evaluation.runner import EvaluationError, describe_model, run_cases, select_cases, sha256
from app.golden.__main__ import (
    DEFAULT_DATASET,
    CommandError,
    ask_token,
    dump_dataset,
    load_dataset,
    open_evidence,
)
from app.observability.models import with_usage
from app.observability.store import TraceStore
from app.reviewers import find_reviewer
from app.schemas.evaluation import DatasetInfo, EvaluationRun, ModelInfo
from app.schemas.golden import Criterion, GoldenCase
from app.schemas.judging import JudgmentRun, Target

DEFAULT_OUT = REPO_ROOT / "data" / "evaluations"
DEFAULT_RUBRIC = REPO_ROOT / "docs" / "evaluation-rubric.md"
CASES_FAILED = 3  # the result was saved, but some cases have no answer or some scores are missing


def connect_model() -> tuple[LanguageModel, ModelInfo]:
    settings = get_ollama_settings()
    return OllamaClient(settings), describe_model(settings)


def connect_judge() -> tuple[JudgeModel, ModelInfo]:
    settings = get_judge_settings()
    model = describe_judge(settings)
    return with_usage(OllamaJudge(settings, enforces_schemas(model.server_version))), model


def _traces(args: argparse.Namespace) -> TraceStore:
    return TraceStore(get_traces_path(args.db or get_db_path()))


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


def _new_folder(out: Path, run: EvaluationRun) -> Path:
    """Never reuse a folder, so that no earlier run can be overwritten."""
    base, number = run.run_id, 1
    while True:
        try:
            (out / run.run_id).mkdir(parents=True)
            return out / run.run_id
        except FileExistsError:
            number += 1
            run.run_id = f"{base}-{number}"


def _run(args: argparse.Namespace) -> tuple[Path, EvaluationRun]:
    dataset = load_dataset(args.dataset)
    rubric_text = args.rubric.read_text(encoding="utf-8")
    rubric_version, levels = parse_rubric(rubric_text)
    if rubric_version != dataset.rubric_version:
        raise CommandError(
            f"the dataset needs rubric {dataset.rubric_version}, but {args.rubric.name} is "
            f"version {rubric_version}"
        )
    connection = open_evidence(args.db or get_db_path())
    try:
        cases = select_cases(connection, dataset, args.split, args.case)
        if unknown := {c.criterion for case in cases for c in case.criteria} - set(levels):
            raise CommandError(f"the rubric does not define: {', '.join(sorted(unknown))}")
        llm, model = connect_model()
        if args.split == "test":
            print("Held-out split: do not tune the assistant on these results.")
        info = DatasetInfo(
            version=dataset.dataset_version,
            sha256=sha256(args.dataset.read_text(encoding="utf-8")),
            rubric_version=rubric_version,
            rubric_sha256=sha256(rubric_text),
        )
        run = run_cases(connection, dataset, info, args.split, cases, llm, model, print, _traces(args))
    finally:
        connection.close()
    planned = run.run_id
    folder = _new_folder(args.out, run)
    if run.run_id != planned:
        _traces(args).rename("run_id", planned, run.run_id)
    _write(folder / "run.json", run.model_dump_json(indent=2) + "\n")
    # The exact cases and rubric, so that later edits cannot change what this run meant.
    snapshot = dataset.model_copy(update={"cases": cases})
    _write(folder / "golden_snapshot.json", dump_dataset(snapshot))
    _write(folder / "rubric_snapshot.md", rubric_text)
    _write(folder / "report.md", build_report(run))
    checks = run.metrics.all_final_checks
    print(f"{checks.passed} of {checks.applicable} answers passed every automatic check")
    print(f"Report: {folder / 'report.md'}")
    if run.metrics.errors:
        print(f"{run.metrics.errors} cases failed to run", file=sys.stderr)
    return folder, run


def command_run(args: argparse.Namespace) -> int:
    return CASES_FAILED if _run(args)[1].metrics.errors else 0


def _open_run(args: argparse.Namespace) -> tuple[Path, EvaluationRun]:
    name = args.run_id
    if name == "latest":
        name = max((p.parent.name for p in args.out.glob("*/run.json")), default="latest")
    path = args.out / name / "run.json"
    if not path.is_file():
        raise CommandError(f"no run {args.run_id!r} in {args.out}")
    return path.parent, EvaluationRun.model_validate_json(path.read_text(encoding="utf-8"))


def command_report(args: argparse.Namespace) -> int:
    folder, run = _open_run(args)
    _write(folder / "report.md", build_report(run))
    print(f"Report: {folder / 'report.md'}")
    return 0


def _snapshot(folder: Path) -> list[GoldenCase]:
    return load_dataset(folder / "golden_snapshot.json").cases


def _write_scores(folder: Path, run: EvaluationRun) -> Path:
    reviews = load_all(folder, run, criteria_of(_snapshot(folder)))
    if not reviews:
        raise CommandError(f"nobody has scored {run.run_id} yet")
    _write(folder / "human_review.md", build_human_report(run, reviews))
    return folder / "human_review.md"


def _open_session(args: argparse.Namespace) -> Session:
    """Identify the reviewer by token. Everything is saved in that person's name."""
    folder, run = _open_run(args)
    _, rubric = parse_rubric((folder / "rubric_snapshot.md").read_text(encoding="utf-8"))
    connection = open_evidence(args.db or get_db_path())
    try:
        reviewer = find_reviewer(connection, ask_token().strip())
    finally:
        connection.close()
    if reviewer is None:
        raise CommandError("this access token is not valid; nothing was changed")
    return Session(folder, run, _snapshot(folder), rubric, reviewer, args.target, input, print)


def _refresh_scores(session: Session) -> None:
    """Do not leave an older report showing scores that have changed."""
    if (session.run_dir / "human_review.md").is_file():
        print(f"Updated: {_write_scores(session.run_dir, session.run)}")


def command_review(args: argparse.Namespace) -> int:
    if unknown := set(args.redo) - set(_open_run(args)[1].selected_cases):
        raise CommandError(f"not in this run: {', '.join(sorted(unknown))}")
    session = _open_session(args)
    print("Score before you open the reports, so that they do not influence you.")
    count = session.review(args.redo)
    print(f"{count} cases scored by {session.reviewer.name}")
    if count:
        _refresh_scores(session)
    return 0


def command_edit(args: argparse.Namespace) -> int:
    session = _open_session(args)
    if session.reviewer.name.casefold() != args.reviewer.strip().casefold():
        raise CommandError(
            f"this token belongs to {session.reviewer.name}, who cannot edit the scores of "
            f"{args.reviewer}; nothing was changed"
        )
    if session.edit(args.case, args.criterion):
        print(f"Saved. The previous scores of {args.case} are kept in the history.")
        _refresh_scores(session)
    return 0


def command_scores(args: argparse.Namespace) -> int:
    print(f"Report: {_write_scores(*_open_run(args))}")
    return 0


def _judgments_root(args: argparse.Namespace) -> Path:
    return args.out.parent / "judgments"


def _probes_root(args: argparse.Namespace) -> Path:
    return args.out.parent / "judge_probes"


def _queue(
    args: argparse.Namespace, run_dir: Path, run: EvaluationRun, judgment: JudgmentRun
) -> tuple[list[QueueItem], list[SavedReview], str]:
    if judgment.outputs_sha256 != run.outputs_sha256:
        raise CommandError(
            f"{judgment.judgment_id} judged other answers than the ones in {run.run_id}"
        )
    cases = _snapshot(run_dir)
    reviews = load_all(run_dir, run, criteria_of(cases))
    use_confidence, note = confidence_note(_probes_root(args), judgment.judge)
    found = compare(run, judgment, reviews)
    return build_queue(judgment, cases, found, use_confidence), reviews, note


def _write_judge_report(
    args: argparse.Namespace, folder: Path, run_dir: Path, run: EvaluationRun
) -> None:
    judgment = load_judgment(folder / FILE_NAME)
    queue, reviews, note = _queue(args, run_dir, run, judgment)
    _write(folder / "report.md", build_judge_report(run, judgment, reviews, queue, note))
    points = sum(len(item.entries) for item in queue)
    print(f"Review queue: {points} points in {len(queue)} of {len(judgment.cases)} answers")
    print(f"Judge report: {folder / 'report.md'}")


def _judge(
    args: argparse.Namespace,
    folder: Path,
    run: EvaluationRun,
    judge: tuple[JudgeModel, ModelInfo],
    only: list[str],
) -> int:
    llm, model = judge
    if model.name == run.model.name:
        print("Warning: the judge is the assistant's own model, so it may favor its own style.")
    root = _judgments_root(args)
    judgment = judge_run(
        run,
        _snapshot(folder),
        (folder / "rubric_snapshot.md").read_text(encoding="utf-8"),
        llm,
        model,
        args.target,
        only,
        {} if args.no_reuse else reusable_calls(root, print),
        print,
        _traces(args),
    )
    planned, saved = judgment.judgment_id, save_judgment(root, judgment)
    if judgment.judgment_id != planned:
        _traces(args).rename("judgment_id", planned, judgment.judgment_id)
    _write_judge_report(args, saved, folder, run)
    failed = sum(v.status == "failed" for case in judgment.cases for v in case.verdicts)
    if failed:
        print(f"{failed} scores are missing: the judge gave no usable reply", file=sys.stderr)
    return CASES_FAILED if failed else 0


def command_judge(args: argparse.Namespace) -> int:
    folder, run = _open_run(args)
    if run.split == "test" and not args.held_out:
        raise CommandError(
            f"{run.run_id} holds held-out answers. Judge it only for a final measurement, with "
            "--held-out"
        )
    return _judge(args, folder, run, connect_judge(), args.case)


def _open_judgment(args: argparse.Namespace, run: EvaluationRun) -> Path:
    folder = find_judgment(_judgments_root(args), run.run_id, args.judgment)
    if folder is None:
        wanted = "" if args.judgment == "latest" else f" as {args.judgment}"
        raise CommandError(f"{run.run_id} has not been judged{wanted} yet")
    return folder


def command_judge_report(args: argparse.Namespace) -> int:
    run_dir, run = _open_run(args)
    _write_judge_report(args, _open_judgment(args, run), run_dir, run)
    return 0


def command_queue(args: argparse.Namespace) -> int:
    """Only prints. Nothing is asked and nothing is written."""
    run_dir, run = _open_run(args)
    judgment = load_judgment(_open_judgment(args, run) / FILE_NAME)
    queue, reviews, note = _queue(args, run_dir, run, judgment)
    print(f"# {judgment.judgment_id} of {run.run_id}\n")
    print("\n".join(summary_lines(judgment, compare(run, judgment, reviews), queue)))
    if args.summary:
        return 0
    for item in queue:
        if args.reason:
            item.entries = [e for e in item.entries if e.reason in args.reason]
    wanted = [i for i in queue if i.entries and (not args.case or i.case_key in args.case)]
    print("\n".join(queue_lines(wanted) or ["Nothing to review here.\n"]))
    print(note)
    return 0


def command_probe(args: argparse.Namespace) -> int:
    if args.set == "measurement" and not args.final:
        raise CommandError(
            "the measurement fixtures are only for a finished judge. Use --set development while you "
            "change it, and add --final to measure"
        )
    fixtures, digest = load_fixtures(args.set)
    llm, model = connect_judge()
    root = _probes_root(args)
    earlier = load_probes(root)
    run = run_probe(args.set, fixtures, digest, Judge(llm, judge_config(model), {}), print)
    folder = root / run.probe_id
    folder.mkdir(parents=True)
    _write(folder / PROBE_FILE, run.model_dump_json(indent=2) + "\n")
    _write(folder / "report.md", build_probe_report(run, earlier))
    right = sum(row.given == row.expected for row in run.rows)
    print(f"{right} of {len(run.rows)} expected scores")
    print(f"Report: {folder / 'report.md'}")
    return 0


def command_full(args: argparse.Namespace) -> int:
    judge = connect_judge()  # find out now, not after the assistant has answered everything
    folder, run = _run(args)
    judged = _judge(args, folder, run, judge, [])
    return CASES_FAILED if run.metrics.errors else judged


def _add_judge_options(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--target",
        choices=get_args(Target),
        default="final",
        help="judge the whole answer, the model's sentences in it, or the model's first reply",
    )
    command.add_argument(
        "--no-reuse", action="store_true", help="ask again even if nothing changed"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.evaluation", description=__doc__)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="where runs are saved")
    parser.add_argument("--db", type=Path, default=None, help="default: CAR_DB_PATH or data/local")
    commands = parser.add_subparsers(dest="command", required=True)

    for name, action, text in (
        ("run", command_run, "ask the assistant every approved case of one split"),
        ("full", command_full, "run, then judge the answers and write both reports"),
    ):
        run = commands.add_parser(name, help=text)
        run.add_argument("--split", choices=("calibration", "test"), default="calibration")
        run.add_argument("--case", action="append", default=[], help="only this case; repeatable")
        run.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
        run.add_argument("--rubric", type=Path, default=DEFAULT_RUBRIC)
        run.set_defaults(action=action)
        if name == "full":
            _add_judge_options(run)

    judge = commands.add_parser("judge", help="score the saved answers of a run with an LLM")
    judge.add_argument("--run", dest="run_id", default="latest", help="default: latest")
    judge.add_argument("--case", action="append", default=[], help="only this case; repeatable")
    judge.add_argument("--held-out", action="store_true", help="allow a run of the test split")
    _add_judge_options(judge)
    judge.set_defaults(action=command_judge)

    again = commands.add_parser(
        "judge-report", help="rebuild the latest judge report, for example after human scoring"
    )
    again.add_argument("--run", dest="run_id", default="latest", help="default: latest")
    again.set_defaults(action=command_judge_report)

    queue = commands.add_parser("queue", help="show what a person has to decide; changes nothing")
    queue.add_argument("--run", dest="run_id", default="latest", help="default: latest")
    queue.add_argument("--summary", action="store_true", help="only the summary")
    queue.add_argument("--case", action="append", default=[], help="only this case; repeatable")
    queue.add_argument(
        "--reason",
        action="append",
        default=[],
        choices=get_args(Reason),
        help="only this reason; repeatable",
    )
    queue.set_defaults(action=command_queue)
    for command in (again, queue):
        command.add_argument("--judgment", default="latest", help="folder name; default: latest")

    probe = commands.add_parser("probe", help="measure the judge on answers with planted flaws")
    probe.add_argument("--set", choices=get_args(FixtureSet), default="development")
    probe.add_argument("--final", action="store_true", help="allow the measurement set")
    probe.set_defaults(action=command_probe)

    for name, action, text in (
        ("report", command_report, "rebuild report.md from run.json"),
        ("review", command_review, "score the responses yourself; asks for your reviewer token"),
        ("edit", command_edit, "correct your scores for one case; asks for your reviewer token"),
        ("scores", command_scores, "write human_review.md from everyone's scores"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("run_id", nargs="?", default="latest", help="default: latest")
        command.set_defaults(action=action)
        if name in ("review", "edit"):
            command.add_argument(
                "--target",
                choices=("final", "model"),
                default="final",
                help="score the whole answer, or only the model's sentences",
            )
        if name == "review":
            command.add_argument("--redo", action="append", default=[], help="score a case again")
        if name == "edit":
            command.add_argument("--case", required=True, help="for example GC-001")
            command.add_argument("--reviewer", required=True, help="must be the token's owner")
            command.add_argument(
                "--criterion",
                action="append",
                default=[],
                choices=get_args(Criterion),
                help="edit only this criterion; repeatable (default: go through all)",
            )

    # Windows terminals may default to a code page without '³' or '−'.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    args = parser.parse_args(argv)
    try:
        return args.action(args)
    except (CommandError, EvaluationError) as error:
        print(f"error: {error}", file=sys.stderr)
    except (OSError, ValidationError, ValueError) as error:
        print(f"error: {type(error).__name__}: {error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
