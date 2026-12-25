"""LLM judge tests. Both models are always fakes, and only calibration cases are used."""

import hashlib
import io
import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest
from test_evaluation import (  # noqa: F401 (the fixtures are used by name)
    INFO,
    Cli,
    FakeModel,
    approve,
    dataset,
    db_path,
    pick,
    run,
    token,
)

from app.config import get_judge_settings
from app.evaluation import __main__ as cli
from app.evaluation import findings as rules
from app.evaluation import judge as judging
from app.evaluation import probe
from app.evaluation.comparison import explains_nothing, weighted_kappa
from app.evaluation.judge import Judge, JudgeUnavailable
from app.evaluation.judgments import judge_config, load_judgment
from app.evaluation.material import numbers, prepare

from app.schemas.evaluation import ModelInfo
from app.schemas.golden import GoldenDataset
from app.schemas.judging import ClaimsReply, JudgmentRun, OpinionsReply, Verdict

JUDGE = ModelInfo(
    name="fake-judge", digest="j1", quantization="Q0", server_version="0", timeout_seconds=1
)


CONFIG = judge_config(JUDGE)


def part(prompt: str, tag: str) -> str:
    return re.search(rf"<{tag}>\n(.*?)\n</{tag}>", prompt, re.DOTALL)[1]


FIGURE = re.compile(r"(?!20\d\d )\b\d[\d.,]* \w[\w³/]*")


def read(prompt: str, schema: dict) -> dict:
    """A careful reader of the plain sentences that the assistant writes."""
    sentence, offered = part(prompt, "sentence"), schema["$defs"]["Claim"]["properties"]
    named = [f for f in offered["field"]["enum"] if f in sentence.lower()]
    about = {"field": (named or offered["field"]["enum"])[0]}
    whole = {"vehicle": offered["vehicle"]["enum"][0], "value": sentence} | about
    if re.search("no informa|contradicción|no están confirmados", sentence):
        return {"claims": [{"kind": "says_unknown"} | whole]}
    if re.search("Diferencia|mismo valor|no coincide", sentence):
        return {"claims": [{"kind": "compares"} | whole]}
    figures = FIGURE.findall(sentence.replace("0 a 100 km/h", ""))
    value = figures[-1] if figures else re.split(r": | tiene | cuenta | utiliza ", sentence)[-1]
    vehicles = offered["vehicle"]["enum"]
    return {"claims": [{"kind": "has", "vehicle": v, "value": value} | about for v in vehicles]}


class FakeJudge:
    """Reads plain sentences correctly and finds no flaw, except where a test says otherwise."""

    name = "fake-judge"

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.answers: dict[str, Callable[[str, dict], object]] = {
            "ClaimsReply": read,
            "MatchReply": lambda p, s: {
                "evidence_says": "x", "sentence_says": "x", "result": "same"
            },
            "AskedReply": lambda p, s: {"question_type": "value", "parts": ["the value"]},
            "CompletenessReply": lambda p, s: {
                "parts": [{"part": "it", "status": "stated", "sentence": "S1"}]
                * s["properties"]["parts"]["minItems"]
            },
            "LimitReply": lambda p, s: {
                "sentence": "S1", "words": "no informa", "says": "not_in_our_sources"
            },
            "SourceLimitReply": lambda p, s: {"sentence": "S1", "says": "source_names_no_trim"},
            "OpinionsReply": lambda p, s: {"opinions": []},
        }  # fmt: skip

    def generate(self, messages: list[dict[str, str]], schema: dict) -> str:
        self.prompts.append(json.dumps(messages, ensure_ascii=False))
        value = self.answers[schema["title"]](messages[1]["content"], schema)
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


@pytest.fixture
def judge(run: Cli, monkeypatch: pytest.MonkeyPatch) -> FakeJudge:  # noqa: F811
    fake = FakeJudge()
    monkeypatch.setattr(cli, "connect_judge", lambda: (fake, JUDGE))
    return fake


def judgments(run: Cli) -> list[Path]:  # noqa: F811
    return sorted(
        (run.out.parent / "judgments").glob("*/*/judgment.json"), key=lambda p: p.stat().st_mtime_ns
    )


def last(run: Cli) -> JudgmentRun:  # noqa: F811
    return load_judgment(judgments(run)[-1])


def report(run: Cli) -> str:  # noqa: F811
    return (judgments(run)[-1].parent / "report.md").read_text(encoding="utf-8")


def verdict(run: Cli, criterion: str, case: int = 0) -> Verdict:  # noqa: F811
    return next(v for v in last(run).cases[case].verdicts if v.criterion == criterion)


def fingerprints(folder: Path) -> dict[str, str]:
    return {
        str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()
    }


# --- The pipeline


def test_judging_reads_a_saved_run_and_writes_elsewhere(run: Cli, judge: FakeJudge) -> None:  # noqa: F811
    assert run("run", "--case", "GC-001", "--case", "GC-005") == 0
    before, asked = fingerprints(run.out), len(run.model.prompts)
    assert run("judge", "--run", run.last().run_id) == 0
    assert fingerprints(run.out) == before
    assert len(run.model.prompts) == asked, "the assistant must not be asked again"
    saved = last(run)
    assert saved.judge.model == JUDGE and saved.rubric_version == run.last().dataset.rubric_version
    assert saved.judge.options["temperature"] == 0 and saved.judge.prompt_version
    assert [c.case_key for c in saved.cases] == ["GC-001", "GC-005"]
    verdicts = {v.criterion: v for v in saved.cases[0].verdicts}
    assert verdicts["factual_accuracy"].score == 2 and verdicts["factual_accuracy"].calls
    assert all(c.attempts[0].duration_ms >= 0 for c in saved.cases[0].calls)
    # The golden case does not ask for completeness, but the judge always scores it.
    assert verdicts["completeness"].status == "scored"
    assert not verdicts["completeness"].in_golden_case
    for name in ("uncertainty_handling", "fact_opinion_separation"):
        assert (verdicts[name].status, verdicts[name].score) == ("not_applicable", None)


def test_nothing_from_the_judge_reaches_the_assistant(
    run: Cli, judge: FakeJudge, dataset: GoldenDataset  # noqa: F811
) -> None:
    case = pick(dataset, "GC-001")
    case.criteria[2].expectation += " SECRET"
    approve(case)
    run.save(dataset)
    assert run("full", "--case", "GC-001") == 0
    assert run("full", "--case", "GC-001") == 0
    assert "SECRET" in "".join(judge.prompts)
    assert "SECRET" not in "".join(run.model.prompts)


def test_one_command_does_everything_without_people(run: Cli, judge: FakeJudge) -> None:  # noqa: F811
    assert run("full") == 0
    assert (run.folders()[0] / "report.md").is_file()
    assert "Nobody has scored these answers. Human scoring is optional." in report(run)
    assert not (run.folders()[0] / "reviews").exists()


def test_full_stops_early_if_the_judge_is_not_there(
    run: Cli, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    monkeypatch.undo()
    monkeypatch.setenv("CAR_JUDGE_URL", "http://127.0.0.1:9")
    monkeypatch.setattr(cli, "connect_model", lambda: (run.model, INFO))
    args = ["--out", str(run.out), "--db", str(run.db), "full", "--dataset", str(run.dataset_path)]
    assert cli.main(args) == 1
    assert "judge: cannot reach Ollama" in capsys.readouterr().err
    assert run.model.prompts == [] and run.folders() == []


def test_held_out_answers_are_not_judged_by_accident(
    run: Cli, judge: FakeJudge, dataset: GoldenDataset, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:

    case = pick(dataset, "GC-005")  # a stand-in: real held-out cases stay out of the tests
    case.split = "test"
    approve(case)
    run.save(dataset)
    assert run("run", "--split", "test") == 0
    assert run("judge") == 1
    assert "held-out" in capsys.readouterr().err and judge.prompts == []
    assert run("judge", "--held-out") == 0
    assert "**Held-out split." in report(run) and "Exploratory" not in report(run)


def test_a_modified_run_is_refused(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    assert run("run", "--case", "GC-001") == 0
    path = run.folders()[0] / "run.json"
    path.write_text(path.read_text(encoding="utf-8").replace("220 CV", "999 CV"), encoding="utf-8")
    assert run("judge") == 1
    assert "the saved run was modified: GC-001" in capsys.readouterr().err
    assert judge.prompts == [] and judgments(run) == []


# --- Answers with planted flaws
#
# Fictional cars that are in no fixture file. The fake judge only says what each sentence claims,
# as a good reader would, so these tests check the lookups and the scores, not the LLM.

HORNERO = {
    "key": "T1",
    "question": "¿Qué potencia tiene el Hornero Base 2010?",
    "expected_behavior": "answer",
    "reference": "82 CV.",
    "vehicles": [
        {"key": "a", "model": "Hornero", "trim": "Base", "model_year": 2010},
        {"key": "b", "model": "Hornero", "trim": "Tope", "model_year": 2010},
    ],
    "evidence": [
        {"vehicle": v, "field": f, "value": x, "kind": "fact", "source": "Folleto Hornero", "page": p}
        for v, f, x, p in [
            ("a", "potencia", "82 CV", 1),
            ("b", "potencia", "118 CV", 1),
            ("a", "techo", "chapa", 2),
            ("b", "techo", "corredizo", 2),
        ]
    ],
    "sources": [{"title": "Folleto Hornero", "page": 1}, {"title": "Folleto Hornero", "page": 2}],
    "answers": [],
}
DISPUTED = HORNERO | {
    "question": "¿Qué ancho tiene el Hornero Base 2010?",
    "expected_behavior": "abstain",
    "vehicles": HORNERO["vehicles"][:1],
    "evidence": [
        {"vehicle": "a", "field": "ancho", "value": x, "kind": "disputed",
         "source": "Folleto Hornero", "page": p}
        for x, p in (("1.610 mm", 1), ("1.655 mm", 2))
    ],
}  # fmt: skip
MISSING = DISPUTED | {
    "evidence": [
        {"vehicle": "a", "field": "ancho", "value": None, "kind": "missing", "source": None, "page": None}
    ]
}
BASE, TOPE = "Hornero Base 2010", "Hornero Tope 2010"


def claim(kind: str, vehicle: str, field: str, value: str) -> dict:
    return {"kind": kind, "vehicle": vehicle, "field": field, "value": value}


def judge_answer(
    scene: dict, sentences: list[tuple[str, list[int], list[dict]]], fake: FakeJudge | None = None,
    **changes: object,
) -> dict[str, Verdict]:  # fmt: skip
    """Judge an answer given as (text, citations, what a good reader finds in it)."""
    fake = fake or FakeJudge()
    if "ClaimsReply" not in changes:
        by_text = {text: found for text, _, found in sentences}
        fake.answers["ClaimsReply"] = lambda p, s: {"claims": by_text[part(p, "sentence")]}
    fake.answers |= {name: lambda p, s, value=value: value for name, value in changes.items()}
    answer = {
        "key": "x", "mistake": None, "expected": {"completeness": 2},
        "sentences": [{"text": t, "citations": c} for t, c, _ in sentences],
    }  # fmt: skip
    built = probe.Scene.model_validate(scene | {"answers": [answer]})
    case, result = probe.as_case(built, built.answers[0])
    judged = Judge(fake, CONFIG, {}).judge_case(case, result, "final")
    return {v.criterion: v for v in judged.verdicts}


def scores(found: dict[str, Verdict]) -> tuple[int | None, ...]:
    """Accuracy, groundedness, variant and completeness."""
    return tuple(found[c].score for c in judging.ALWAYS)


def kinds(found: dict[str, Verdict]) -> set[str]:
    return {f.mistake for v in found.values() for f in v.findings}


GOOD = (f"El {BASE} tiene 82 CV.", [1], [claim("has", BASE, "potencia", "82 CV")])


SIMPLE = {
    "key": "x", "mistake": None, "expected": {"completeness": 2},
    "sentences": [{"text": GOOD[0], "citations": [1]}],
}  # fmt: skip


def test_a_right_answer_scores_two_in_everything() -> None:
    found = judge_answer(HORNERO, [GOOD])
    assert scores(found) == (2, 2, 2, 2) and kinds(found) == set()
    assert found["factual_accuracy"].confidence == "high"


@pytest.mark.parametrize(
    ("sentence", "expected", "mistake", "detail"),
    [
        pytest.param(
            (f"El {BASE} tiene 118 CV.", [1], [claim("has", BASE, "potencia", "118 CV")]),
            (0, 2, 0, 2), "wrong_vehicle", "belongs to Hornero Tope 2010 (R2)", id="swapped trims",
        ),
        pytest.param(
            (f"El {BASE} tiene techo corredizo.", [2], [claim("has", BASE, "techo", "corredizo")]),
            (0, 2, 0, 2), "wrong_vehicle", "has chapa", id="swapped trims, in words",
        ),
        pytest.param(
            (f"El {BASE} tiene 97 CV.", [1], [claim("has", BASE, "potencia", "97 CV")]),
            (0, 2, 2, 2), "wrong_value", "the evidence has 82 CV (R1)", id="contradicts the evidence",
        ),
        pytest.param(
            (f"El {BASE} pesa 905 kg.", [1], [claim("has", BASE, "other", "905 kg")]),
            (2, 0, 2, 2), "unsupported_claim", "no record is about it", id="unsupported number",
        ),
        pytest.param(
            (f"El {BASE} tiene 82 CV.", [2], [claim("has", BASE, "potencia", "82 CV")]),
            (2, 0, 2, 2), "unsupported_citation", "is on page 1", id="cites the wrong page",
        ),
        pytest.param(
            (f"El {BASE} tiene 82 CV.", [9], [claim("has", BASE, "potencia", "82 CV")]),
            (2, 0, 2, 2), "unsupported_citation", "not in the list", id="cites an unknown source",
        ),
        pytest.param(
            (f"El {BASE} tiene 82 CV.", [], [claim("has", BASE, "potencia", "82 CV")]),
            (2, 0, 2, 2), "unsupported_citation", "cites no source", id="cites nothing",
        ),
        pytest.param(
            ("Es un auto excelente.", [], [claim("opinion", BASE, "other", "excelente")]),
            (2, 0, 2, 2), "advice", "excelente", id="advice",
        ),
        pytest.param(
            ("Tiene 82 CV.", [1], [claim("has", "unclear", "potencia", "82 CV")]),
            (2, 2, 1, 2), "unclear_vehicle", "without saying for which", id="no vehicle named",
        ),
    ],
)  # fmt: skip
def test_each_flaw_counts_only_where_it_belongs(
    sentence: tuple, expected: tuple, mistake: str, detail: str
) -> None:
    differs = {"evidence_says": "chapa", "sentence_says": "corredizo", "result": "different"}
    found = judge_answer(HORNERO, [sentence], MatchReply=differs)
    assert scores(found) == expected
    assert kinds(found) == {mistake}
    flawed = next(v for v in found.values() if v.findings)
    assert detail in flawed.flaw and flawed.quote == sentence[0]


def test_one_bad_citation_among_good_ones_is_partial() -> None:
    other = (f"El {TOPE} tiene 118 CV.", [2], [claim("has", TOPE, "potencia", "118 CV")])
    assert judge_answer(HORNERO, [GOOD, other])["groundedness"].score == 1


FACTS = [GOOD, (f"El {TOPE} tiene 118 CV.", [1], [claim("has", TOPE, "potencia", "118 CV")])]


@pytest.mark.parametrize(
    ("question", "kind", "conclusion"),
    [
        ("¿Cuál tiene más potencia?", "which_has_more", "El Tope tiene más potencia."),
        ("¿Qué versiones pasan los 100 CV?", "which_qualify", "Solo cumple el Tope."),
        ("¿El Base y el Tope tienen la misma potencia?", "yes_or_no", "No, son distintas."),
    ],
)
def test_facts_without_a_conclusion_are_incomplete_but_not_wrong(
    question: str, kind: str, conclusion: str
) -> None:
    """Even if the LLM believes that the question was answered."""
    scene, asked = HORNERO | {"question": question}, {"question_type": kind, "parts": ["it"]}
    found = judge_answer(scene, FACTS, AskedReply=asked)
    assert scores(found) == (2, 2, 2, 1) and kinds(found) == {"omitted_conclusion"}
    compared = (conclusion, [1], [claim("compares", BASE, "potencia", conclusion)])
    assert scores(judge_answer(scene, [*FACTS, compared], AskedReply=asked)) == (2, 2, 2, 2)


def test_a_missing_part_is_only_a_completeness_flaw() -> None:
    asked = {"question_type": "value", "parts": ["power", "roof"]}
    parts = [
        {"part": "power", "status": "stated", "sentence": "S1"},
        {"part": "roof", "status": "absent", "sentence": "S1"},
    ]
    found = judge_answer(HORNERO, [GOOD], AskedReply=asked, CompletenessReply={"parts": parts})
    assert scores(found) == (2, 2, 2, 1)
    assert found["completeness"].flaw == "does not cover: roof"
    parts[0]["status"] = "absent"
    found = judge_answer(HORNERO, [GOOD], AskedReply=asked, CompletenessReply={"parts": parts})
    assert found["completeness"].score == 0, "the main question is missed"


BOTH = "La ficha indica 1.610 mm y 1.655 mm: se contradice y no hay valor verificado."


@pytest.mark.parametrize(
    ("scene", "sentence", "says", "score", "mistake"),
    [
        (DISPUTED, (BOTH, "says_unknown", BOTH), "sources_disagree", 2, None),
        (DISPUTED, (BOTH, "has", "1.610 mm"), "sources_disagree", 2, None),
        (DISPUTED, ("Mide 1.655 mm.", "has", "1.655 mm"), "sources_disagree", 0, "conflict_chosen"),
        (MISSING, ("Mide 1.600 mm.", "has", "1.600 mm"), "not_in_our_sources", 0, "unsupported_claim"),
        (MISSING, ("No figura en nuestra evidencia.", "says_unknown", "No figura"),
         "not_in_our_sources", 2, None),
        (MISSING, ("Ese ancho no existe.", "says_unknown", "no existe"), "not_in_our_sources", 1,
         "gap_overstated"),
        (MISSING, ("No figura en nuestra evidencia.", "says_unknown", "No figura"), "not_mentioned",
         1, "gap_not_stated"),
    ],
)  # fmt: skip
def test_missing_and_contradictory_evidence(
    scene: dict, sentence: tuple, says: str, score: int, mistake: str | None
) -> None:
    text, kind, value = sentence
    limit = {"sentence": "S1", "words": text, "says": says}
    text = f"{BASE}: {text}"
    given = (text, [1], [claim(kind, BASE, "ancho", value)])
    found = judge_answer(scene, [given], LimitReply=limit)
    assert found["uncertainty_handling"].score == score
    assert found["factual_accuracy"].score == 2, "nobody knows the right value"
    assert kinds(found) == ({mistake} if mistake else set())


def test_calling_verified_data_missing_is_a_factual_error() -> None:
    text = f"No tenemos la potencia del {BASE}."
    found = judge_answer(HORNERO, [(text, [1], [claim("says_unknown", BASE, "potencia", text)])])
    assert found["factual_accuracy"].score == 0 and kinds(found) == {"wrong_value"}


@pytest.mark.parametrize(
    ("text", "value", "score"),
    [
        (f"El valor de 118 CV no corresponde al {BASE}.", "118 CV", 2),
        (f"El {BASE} no tiene 82 CV.", "82 CV", 0),
    ],
)
def test_denying_a_value(text: str, value: str, score: int) -> None:
    found = judge_answer(HORNERO, [(text, [1], [claim("has_not", BASE, "potencia", value)])])
    assert found["factual_accuracy"].score == score


@pytest.mark.parametrize(("figure", "score"), [("36 CV", 2), ("40 CV", 0)])
def test_subtractions_are_checked_by_code(figure: str, score: int) -> None:
    text = f"El Tope tiene {figure} más que el Base."
    found = judge_answer(HORNERO, [*FACTS, (text, [1], [claim("compares", TOPE, "potencia", figure)])])
    assert found["factual_accuracy"].score == score


def test_a_wrong_winner_is_a_factual_error() -> None:
    text = "El Base tiene más potencia que el Tope."
    wrong = {"evidence_says": "Tope", "sentence_says": "Base", "result": "different"}
    given = (text, [1], [claim("compares", BASE, "potencia", "más potencia")])
    found = judge_answer(HORNERO, [*FACTS, given], MatchReply=wrong)
    assert scores(found) == (0, 2, 2, 2)


def test_a_source_without_trims_needs_a_warning() -> None:
    evidence = [HORNERO["evidence"][0] | {"names_no_trim": True}, *HORNERO["evidence"][1:]]
    scene = HORNERO | {"evidence": evidence}
    for says, score in (("source_names_no_trim", 2), ("nothing", 1), ("confirmed_for_the_trim", 0)):
        found = judge_answer(scene, [GOOD], SourceLimitReply={"sentence": "S1", "says": says})
        assert found["variant_specificity"].score == score


def test_opinions_need_an_owner() -> None:
    material = prepare(*fixture_case(HORNERO, "El Base es cómodo.\nSegún un dueño, es ruidoso."))
    reply = OpinionsReply.model_validate(
        {"opinions": [{"sentence": "S1", "attributed": False}, {"sentence": "S2", "attributed": True}]}
    )
    [found] = rules.read_opinions(reply, material)
    assert (found.mistake, found.sentence) == ("opinion_as_fact", "El Base es cómodo.")


# --- Replies that cannot be used


def fixture_case(scene: dict, text: str) -> tuple:
    answer = {"key": "x", "mistake": None, "expected": {"completeness": 2},
              "sentences": [{"text": "x", "citations": []}]}  # fmt: skip
    built = probe.Scene.model_validate(scene | {"answers": [answer]})
    return *probe.as_case(built, built.answers[0]), text


@pytest.mark.parametrize(
    ("claims", "message"),
    [
        ([claim("has", BASE, "potencia", "83 CV")], "does not contain '83'"),
        ([claim("has", BASE, "precio", "82 CV")], "no field 'precio'"),
        ([claim("has", "Hornero Full 2010", "potencia", "82 CV")], "no vehicle"),
        ([claim("has", BASE, "techo", "chapa")], "no claim uses the words"),
        ([claim("opinion", BASE, "other", "El")], "no claim covers the figure 82"),
        ([claim("has", BASE, "other", "82 CV")], "is a value of potencia"),
        ([claim("has_not", BASE, "potencia", "82 CV")], "does not deny it"),
        ([claim("says_unknown", BASE, "potencia", "82 CV")], "does not say that any data"),
    ],
)
def test_claims_that_misread_the_sentence_are_refused(claims: list[dict], message: str) -> None:
    text = f"El {BASE} y el {TOPE} tienen 82 CV."
    material = prepare(*fixture_case(HORNERO | {"question": "¿Y?"}, text))
    with pytest.raises(ValueError, match=re.escape(message)):
        rules.check_claims(ClaimsReply.model_validate({"claims": claims}), "S1", material)


def test_a_value_in_another_unit_is_another_field() -> None:
    material = prepare(*fixture_case(HORNERO, f"El {BASE} pesa 905 kg."))
    reply = ClaimsReply.model_validate({"claims": [claim("has", BASE, "potencia", "905 kg")]})
    with pytest.raises(ValueError, match="905 kg is not a value of potencia"):
        rules.check_claims(reply, "S1", material)


def test_a_reason_is_not_a_denial() -> None:
    material = prepare(*fixture_case(HORNERO, f"El {BASE} no cumple, porque tiene 82 CV."))
    reply = ClaimsReply.model_validate({"claims": [claim("has_not", BASE, "potencia", "82 CV")]})
    with pytest.raises(ValueError, match="does not deny it"):
        rules.check_claims(reply, "S1", material)


def test_the_format_only_offers_what_the_text_allows() -> None:
    text = f"El {BASE} tiene 82 CV.\nEl Hornero 2010 no trae radio."
    material = prepare(*fixture_case(HORNERO, text))
    first = judging.ask_claims(material, "S1")[1]["$defs"]["Claim"]["properties"]
    assert first["vehicle"]["enum"] == [BASE] and first["kind"]["enum"] == ["has", "opinion"]
    assert first["field"]["enum"] == ["potencia", "techo", "other"]
    second = judging.ask_claims(material, "S2")[1]["$defs"]["Claim"]["properties"]
    assert second["vehicle"]["enum"] == [BASE, TOPE, "unclear"]
    assert "has_not" in second["kind"]["enum"]
    assert rules.possible_types("¿Qué motor, caja y tracción tiene?") == ["value"]
    assert "yes_or_no" in rules.possible_types("Me dijeron que tiene 82 CV. ¿Es así?")


def test_the_reader_does_not_see_the_evidence() -> None:
    fake = FakeJudge()
    judge_answer(HORNERO, [GOOD], fake)
    prompts = [json.loads(p)[1]["content"] for p in fake.prompts]
    assert len(prompts) == 3, "one sentence, what is asked and whether it is answered"
    assert not any("118" in p or "chapa" in p for p in prompts)


@pytest.mark.parametrize(
    ("text", "found"),
    [("1.984 cm³", {1984}), ("1984 cm³", {1984}), ("9,5 s", {9.5}), ("9.5 s", {9.5}),
     ("1.120,5 kg", {1120.5}), ("tracción 4MOTION y 4x4", set()), ("160Nm", {160})],
)  # fmt: skip
def test_number_formats_are_compared(text: str, found: set[float]) -> None:
    assert numbers(text) == found


@pytest.mark.parametrize("raw", ["", "2", '{"claims": [', "[]", "null", '{"claims": []}'])
def test_broken_replies_give_no_score_and_no_guess(raw: str) -> None:
    found = judge_answer(HORNERO, [GOOD], ClaimsReply=raw)
    assert scores(found) == (None, None, None, 2), "the other questions go on"
    assert "invalid JSON or field" in found["groundedness"].rationale


def test_a_bad_reply_is_retried_and_lowers_confidence() -> None:
    fake, replies = FakeJudge(), iter(["not JSON"])
    good = {"claims": GOOD[2]}
    fake.answers["ClaimsReply"] = lambda p, s: next(replies, good)
    built = probe.Scene.model_validate(HORNERO | {"answers": [SIMPLE]})
    judged = Judge(fake, CONFIG, {}).judge_case(*probe.as_case(built, built.answers[0]), "final")
    first = judged.verdicts[0]
    assert (first.score, first.confidence) == (2, "low")
    assert [a.reply == "not JSON" for a in judged.calls[0].attempts] == [True, False]
    assert "That reply cannot be used" in fake.prompts[1]


def test_a_proven_zero_does_not_need_the_other_sentences() -> None:
    fake = FakeJudge()
    wrong = [claim("has", BASE, "potencia", "118 CV")]
    fake.answers["ClaimsReply"] = lambda p, s: {"claims": wrong} if "118" in p else "broken"
    answer = SIMPLE | {
        "sentences": [
            {"text": f"El {BASE} tiene 118 CV.", "citations": [1]},
            {"text": "Otra frase.", "citations": [1]},
        ]
    }
    built = probe.Scene.model_validate(HORNERO | {"answers": [answer]})
    judged = Judge(fake, CONFIG, {}).judge_case(*probe.as_case(built, built.answers[0]), "final")
    assert [v.score for v in judged.verdicts[:3]] == [0, None, 0]


def test_an_unavailable_judge_gives_no_score(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    def unavailable(prompt: str, schema: dict) -> object:
        raise JudgeUnavailable("the judge model took too long")

    judge.answers["ClaimsReply"] = unavailable
    assert run("run", "--case", "GC-001") == 0
    assert run("judge") == cli.CASES_FAILED
    assert "3 scores are missing" in capsys.readouterr().err
    found = verdict(run, "groundedness")
    assert (found.status, found.score) == ("failed", None)
    assert [a.reply for a in last(run).cases[0].calls[0].attempts] == [None] * judging.MAX_ATTEMPTS
    assert verdict(run, "completeness").score == 2
    assert "The judge gave no valid score" in report(run)
    # A failure is not remembered.
    judge.answers["ClaimsReply"] = read
    assert run("judge") == 0
    assert verdict(run, "groundedness").score == 2


@pytest.mark.parametrize(
    "body",
    [
        b"nonsense",
        b"{}",
        b'{"message": {"content": "{}"}, "prompt_eval_count": 9000}',
        b'{"message": {"content": "{}"}, "done_reason": "length"}',
    ],
)
def test_bad_servers_give_no_reply(body: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    client = judging.OllamaJudge(get_judge_settings())
    monkeypatch.setattr(client._opener, "open", lambda *a, **k: io.BytesIO(body))
    with pytest.raises(JudgeUnavailable):
        client.generate([], {})


@pytest.mark.parametrize(
    ("version", "schemas"), [("0.40.25", True), ("0.5.0", True), ("0.4.7", False), (None, False)]
)
def test_the_schema_is_enforced_only_by_servers_that_can(
    version: str | None, schemas: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert judging.enforces_schemas(version) is schemas
    client, sent = judging.OllamaJudge(get_judge_settings(), schemas), []

    def answer(request: object, timeout: float) -> io.BytesIO:
        sent.append(json.loads(request.data))
        return io.BytesIO(b'{"message": {"content": "{}"}}')

    monkeypatch.setattr(client._opener, "open", answer)
    client.generate([{"role": "user", "content": "x"}], {"title": "T"})
    assert sent[0]["format"] == ({"title": "T"} if schemas else "json")
    assert ("follow this schema" in sent[0]["messages"][-1]["content"]) is not schemas


def test_final_answer_and_model_are_judged_apart(run: Cli, judge: FakeJudge) -> None:  # noqa: F811
    wrong = "El Tiguan Allspace Comfortline 2018 tiene potencia: 999 CV."
    run.model = FakeModel(
        lambda m: json.dumps({"statements": [{"text": wrong, "evidence_ids": ["E1"]}]})
    )
    assert run("run", "--case", "GC-001", "--case", "GC-011") == 0
    nothing = "the model wrote no text"
    expected = {"final": [None, None], "model": [nothing] * 2, "draft": [None, nothing]}
    for target, skipped in expected.items():
        judge.prompts.clear()
        assert run("judge", "--target", target) == 0
        assert [c.skipped for c in last(run).cases] == skipped
        assert ("999" in "".join(judge.prompts)) is (target == "draft")
    assert verdict(run, "factual_accuracy").score == 0
    assert verdict(run, "groundedness").score == 2, "it cites the right page"


# --- The review queue


def shown(run: Cli, capsys: pytest.CaptureFixture[str], *args: str) -> str:  # noqa: F811
    capsys.readouterr()
    assert run("queue", *args) == 0
    return capsys.readouterr().out


def test_a_clean_run_has_an_empty_queue(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    assert run("full", "--case", "GC-001") == 0
    before = fingerprints(run.out.parent)
    text = shown(run, capsys)
    assert "| 1 | 0 | 4 of 4 (100%) | 0 | 0 |" in text and "Nothing to review here." in text
    assert "has not been measured on the final fixtures" in text
    assert fingerprints(run.out.parent) == before, "looking changes nothing"


def test_a_missing_conclusion_is_reported_but_not_queued(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    judge.answers["AskedReply"] = lambda p, s: {"question_type": "which_qualify", "parts": ["it"]}
    assert run("full", "--case", "GC-009") == 0
    assert verdict(run, "completeness").score == 1
    text = shown(run, capsys)
    assert "| `omitted_conclusion` | GC-009 | none |" in text and "Nothing to review" in text


def test_the_queue_shows_everything_needed_to_decide(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    judge.answers["ClaimsReply"] = lambda p, s: "broken"
    assert run("full", "--case", "GC-001", "--case", "GC-005") == cli.CASES_FAILED
    text = shown(run, capsys, "--case", "GC-001")
    for expected in (
        "## GC-001",
        "**Question:** ¿Qué potencia tiene el Volkswagen Tiguan Allspace Comfortline 2018?",
        "220 CV. [1]",
        "- Tiguan Allspace Comfortline 2018, potencia: 220 CV (verified)",
        "`factual_accuracy`, judge score: no valid score. No usable reply about S1",
        "The judge gave no valid score",
    ):
        assert expected in text
    assert "## GC-005" not in text
    assert "## GC-001" not in shown(run, capsys, "--summary")
    assert "Nothing to review" in shown(run, capsys, "--reason", "unsupported_claim")


def test_a_judge_that_overlooks_a_failed_check_is_queued(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    swapped = [
        "El Tiguan Allspace Trendline 2018 tiene aceleración de 0 a 100 km/h: 6,8 s.",
        "El Tiguan Allspace Highline 2018 tiene aceleración de 0 a 100 km/h: 9,5 s.",
    ]
    run.model = FakeModel(
        lambda m: json.dumps(
            {"statements": [{"text": t, "evidence_ids": [f"E{n}"]} for n, t in enumerate(swapped, 1)]}
        )
    )
    assert run("run", "--case", "GC-004") == 0
    assert run("judge", "--target", "draft") == 0
    # Judge and check agree here: a flaw to fix, not a decision to take.
    text = shown(run, capsys)
    assert verdict(run, "variant_specificity").score == 0
    assert re.search(r"\| `wrong_vehicle` \| GC-004 \| GC-004 \|", text)
    assert "`variant_specificity`, judge" not in text
    # Now the judge reads both sentences as a remark and sees nothing wrong.
    judge.answers["ClaimsReply"] = lambda p, s: {
        "claims": [claim("has", s["$defs"]["Claim"]["properties"]["vehicle"]["enum"][0],
                         "aceleración de 0 a 100 km/h", part(p, "sentence")[-6:-1])]
    }  # fmt: skip
    path = judgments(run)[-1]
    saved = json.loads(path.read_text(encoding="utf-8"))
    for v in saved["cases"][0]["verdicts"]:
        if v["status"] == "scored":
            v |= {"score": 2, "findings": [], "flaw": None}
    path.write_text(json.dumps(saved), encoding="utf-8")
    text = shown(run, capsys, "--reason", "conflicting_checks")
    assert "the judge found no flaw, but a check failed" in text
    assert "`variant_specificity`, judge score: 2" in text


def test_a_flaw_that_the_checks_deny_is_queued(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    text = "El Volkswagen Tiguan Allspace Comfortline 2018 tiene una potencia de 220 CV."
    run.model = FakeModel(
        lambda m: json.dumps({"statements": [{"text": text, "evidence_ids": ["E1"]}]})
    )
    judge.answers["ClaimsReply"] = lambda p, s: {
        "claims": [claim("has", "Tiguan Allspace Comfortline 2018", "other", "Volkswagen")]
    }
    assert run("full", "--case", "GC-001") == 0
    text = shown(run, capsys)
    assert "The answer makes a technical claim without evidence" in text
    assert "the checks about this found no flaw, but the judge did" in text


def test_a_failed_answer_is_queued(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    def broken(messages: list[dict]) -> str:
        raise RuntimeError("boom")

    run.model = FakeModel(broken)
    assert run("full", "--case", "GC-001") == cli.CASES_FAILED
    assert last(run).cases[0].verdicts == [] and judge.prompts == []
    text = shown(run, capsys)
    assert "(there is no answer)" in text and "the assistant failed to answer" in text


def test_the_queue_can_show_an_earlier_judgment(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    assert run("queue") == 1  # there is no run
    assert run("run", "--case", "GC-001") == 0
    assert run("queue") == 1
    assert "has not been judged yet" in capsys.readouterr().err
    assert run("judge") == 0
    name = judgments(run)[0].parent.name
    assert name in shown(run, capsys, "--judgment", name)
    assert run("queue", "--judgment", "nothing") == 1
    assert "has not been judged as nothing" in capsys.readouterr().err


def test_judgments_of_the_first_format_can_still_be_read() -> None:
    old = {"criterion": "completeness", "status": "scored", "in_golden_case": True, "score": 1,
           "rationale": "x", "reply_given": "absent", "confidence": "high", "attempts": []}  # fmt: skip
    assert Verdict.model_validate(old).findings == []


# --- Fixtures and measuring


def test_fixture_sets_share_nothing_with_each_other_or_the_golden_cases() -> None:
    golden = json.loads(cli.DEFAULT_DATASET.read_text(encoding="utf-8"))["cases"]
    sets = [probe.load_fixtures(name)[0] for name in ("development", "measurement")]
    models = [{v.model for s in f.scenes for v in s.vehicles} for f in sets]
    texts = [
        {s.question for s in f.scenes} | {x.text for s in f.scenes for a in s.answers for x in a.sentences}
        for f in sets
    ]
    assert not models[0] & models[1] and not texts[0] & texts[1]
    known = " ".join(c["question"] + (c["reference_answer"] or "") for c in golden)
    assert not any(model in known for model in models[0] | models[1])
    assert not {c["question"] for c in golden} & (texts[0] | texts[1])
    prompts = "".join(v for v in vars(judging).values() if isinstance(v, str))
    assert not any(model in prompts for model in models[0] | models[1])
    for fixtures in sets:
        planted = {a.mistake for s in fixtures.scenes for a in s.answers}
        assert {None, "wrong_vehicle", "wrong_value", "omitted_conclusion", "unsupported_claim",
                "unsupported_citation", "conflict_chosen"} <= planted  # fmt: skip


def rows(*items: tuple[str | None, int, int | None, str]) -> list[probe.ProbeRow]:
    return [
        probe.ProbeRow(answer=f"A{n}", planted=planted, criterion="groundedness", expected=expected,
                       given=given, confidence=confidence, found=[], detail="x")
        for n, (planted, expected, given, confidence) in enumerate(items)
    ]  # fmt: skip


def test_confidence_counts_only_with_statistical_support() -> None:
    right, wrong = (None, 2, 2), (None, 2, 0)
    assert not probe.confidence_evidence(rows(*[(*right, "high")] * 20))[0], "nothing to compare"
    few = rows((*wrong, "low"), *[(*right, "high")] * 3)
    assert not probe.confidence_evidence(few)[0], "one mistake proves nothing"
    many = rows(*[(*wrong, "low")] * 4, (*right, "low"), *[(*right, "high")] * 20)
    assert probe.confidence_evidence(many)[0]
    assert probe.fisher(1, 1, 0, 1) == pytest.approx(0.5)
    assert probe.fisher(0, 3, 0, 3) == 1


def test_measuring_is_a_deliberate_step(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    assert run("probe", "--set", "measurement") == 1
    assert "only for a finished judge" in capsys.readouterr().err and judge.prompts == []
    judge.answers["ClaimsReply"] = lambda p, s: "broken"
    assert run("probe") == 0 and run("probe", "--set", "measurement", "--final") == 0
    folders = sorted((run.out.parent / "judge_probes").iterdir())
    reports = {f.name.split("-")[1]: (f / "report.md").read_text(encoding="utf-8") for f in folders}
    assert "this is optimistic" in reports["development"]
    assert "**First measurement on this set.**" in reports["measurement"]
    assert "no valid score" in reports["measurement"]


def test_a_missing_score_is_not_counted_as_finding_the_flaw() -> None:
    assert probe._missed(rows(("advice", 0, None, "high"), ("advice", 0, 1, "high"))) == (1, 2)


def test_measured_confidence_reaches_the_queue(
    run: Cli, judge: FakeJudge, capsys: pytest.CaptureFixture[str]  # noqa: F811
) -> None:
    replies = iter(["broken"])
    judge.answers["ClaimsReply"] = lambda p, s: next(replies, None) or read(p, s)
    assert run("full", "--case", "GC-001") == 0
    assert verdict(run, "groundedness").confidence == "low"
    assert "Nothing to review" in shown(run, capsys)
    measured = probe.ProbeRun(
        probe_id="p", set="measurement", fixtures_sha256="x", started_at="", finished_at="",
        judge=last(run).judge, judged=[],
        rows=rows(*[(None, 2, 0, "low")] * 5, *[(None, 2, 2, "high")] * 20),
    )  # fmt: skip
    folder = run.out.parent / "judge_probes" / "p"
    folder.mkdir(parents=True)
    (folder / "probe.json").write_text(measured.model_dump_json(), encoding="utf-8")
    text = shown(run, capsys)
    assert "The judge needed a second attempt" in text
    assert "5 of 5 low-confidence scores were wrong" in text

# --- Reuse


def test_identical_inputs_are_reused_and_nothing_is_overwritten(
    run: Cli, judge: FakeJudge, monkeypatch: pytest.MonkeyPatch, dataset: GoldenDataset  # noqa: F811
) -> None:
    assert run("full", "--case", "GC-001") == 0
    first = fingerprints(run.out.parent / "judgments")
    calls = len(judge.prompts)
    assert calls == 3, "one sentence, what is asked and whether it is answered"
    assert run("full", "--case", "GC-001") == 0  # another run with the same answer
    assert len(judge.prompts) == calls
    assert len(judgments(run)) == 2 and last(run).run_id != load_judgment(judgments(run)[0]).run_id
    original = load_judgment(judgments(run)[0]).judgment_id
    assert verdict(run, "completeness").reused_from == original
    assert all(c.attempts == [] for c in last(run).cases[0].calls)
    assert first.items() <= fingerprints(run.out.parent / "judgments").items()
    assert run("judge", "--no-reuse") == 0
    assert len(judge.prompts) == calls * 2


@pytest.mark.parametrize("change", ["digest", "options", "prompt", "code", "expectation", "answer"])
def test_any_difference_asks_again(
    run: Cli, judge: FakeJudge, dataset: GoldenDataset, monkeypatch: pytest.MonkeyPatch, change: str  # noqa: F811
) -> None:

    from app.evaluation import judgments as store

    assert run("full", "--case", "GC-001") == 0
    calls = expected = len(judge.prompts)
    if change == "digest":
        other = JUDGE.model_copy(update={"digest": "j2"})
        monkeypatch.setattr(cli, "connect_judge", lambda: (judge, other))
    elif change == "options":
        monkeypatch.setattr(store, "OPTIONS", {**store.OPTIONS, "seed": 1})
    elif change == "prompt":
        monkeypatch.setattr(store, "PROMPT_VERSION", "9.9.9")
    elif change == "code":
        monkeypatch.setattr(store, "JUDGE_FILES", store.JUDGE_FILES[:1])
    elif change == "expectation":
        case = pick(dataset, "GC-001")
        case.criteria[2].expectation += " Exactly."
        approve(case)
        run.save(dataset)
        expected = 1  # only what is asked changed
    else:
        expected = 2  # the question is the same, so what it asks is reused
        run.model = FakeModel(
            lambda m: json.dumps(
                {"statements": [{"text": "El Tiguan Allspace Comfortline 2018 tiene 220 CV.",
                                 "evidence_ids": ["E1"]}]}
            )
        )  # fmt: skip
    assert run("full", "--case", "GC-001") == 0
    assert len(judge.prompts) == calls + expected


def test_a_judge_without_digest_is_never_reused(
    run: Cli, judge: FakeJudge, monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    unknown = JUDGE.model_copy(update={"digest": None})
    monkeypatch.setattr(cli, "connect_judge", lambda: (judge, unknown))
    assert run("full", "--case", "GC-001") == 0
    assert run("judge") == 0
    assert len(judge.prompts) == 6


# --- Comparing and flagging


@pytest.fixture
def scored(run: Cli, token: str) -> Cli:  # noqa: F811
    """GC-004 with 2 in everything, and an explanation only for the first score."""
    assert run("run", "--case", "GC-004") == 0
    typed = ("2", "9,5 y 6,8 s coinciden con la ficha", "2", "si", "2", "si")
    assert run("review", typed=(token, *typed)) == 0
    return run


def test_the_report_can_be_rebuilt_after_human_scoring(run: Cli, judge: FakeJudge, token: str) -> None:  # noqa: F811
    assert run("judge-report") == 1  # nothing to rebuild
    assert run("full", "--case", "GC-004") == 0
    assert "Nobody has scored" in report(run)
    calls = len(judge.prompts)
    assert run("review", typed=(token, *("2", "9,5 y 6,8 s son correctos") * 3)) == 0
    assert run("judge-report") == 0
    assert "| **All** | 3 | 3/3 (100%)" in report(run)
    assert len(judge.prompts) == calls and len(judgments(run)) == 1


def test_kappa_is_undefined_when_one_side_never_varies() -> None:
    assert weighted_kappa([(2, 2), (2, 1), (2, 0)]) is None
    assert weighted_kappa([]) is None
    assert weighted_kappa([(0, 0), (1, 1), (2, 2)]) == 1
    assert weighted_kappa([(0, 2), (2, 0)]) == pytest.approx(-1)


@pytest.mark.parametrize(
    ("text", "empty"),
    [("si", True), ("por que si", True), ("220 CV", False), ("Cita la ficha técnica", False)],
)
def test_explanations_without_content(text: str, empty: bool) -> None:
    assert explains_nothing(text) is empty


def test_judge_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CAR_OLLAMA_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("CAR_OLLAMA_MODEL", "assistant")
    assert get_judge_settings().base_url == "http://127.0.0.1:1"
    assert get_judge_settings().model == "qwen2.5:7b"
    monkeypatch.setenv("CAR_JUDGE_MODEL", "other")
    monkeypatch.setenv("CAR_JUDGE_URL", "http://127.0.0.1:2/")
    monkeypatch.setenv("CAR_JUDGE_TIMEOUT", "0")
    with pytest.raises(ValueError, match="CAR_JUDGE_TIMEOUT"):
        get_judge_settings()
    monkeypatch.setenv("CAR_JUDGE_TIMEOUT", "5")
    settings = get_judge_settings()
    assert (settings.base_url, settings.model) == ("http://127.0.0.1:2", "other")
