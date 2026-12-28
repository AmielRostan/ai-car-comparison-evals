"""A condition that the source prints with a value goes with it to the customer. Notes do not."""

import json
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import reviewers
from app.chat import checks
from app.chat.guardrails import screen_evidence
from app.chat.prompt import build_messages
from app.chat.retrieval import Retrieval, retrieve
from app.chat.service import answer_question
from app.config import SPECS_DIR
from app.db.database import connect, connect_read_only
from app.evaluation import runner
from app.evaluation.grading import grade
from app.main import create_app
from app.research.claims import extract_document
from app.research.documents import CAPTIVA, CRV_LX_2016, DOCUMENTS
from app.schemas.chat import ChatResponse, EvidenceClaim
from app.schemas.golden import GoldenCase
from app.wording import MEASUREMENT_CONDITIONS
from test_verified_only import Garage, Model

NOTE = "PRIVATE-NOTE 1756"
REASON = "PRIVATE-REASON"
FOLDED = "con la tercera fila de asientos rebatida"
CONDITIONS = {
    "width": (1849, "mm", "without_mirrors", "sin espejos"),
    "height": (1727, "mm", "without_roof_rack", "sin portaequipajes de techo"),
    "luggage_capacity": (477, "l", "third_row_folded", FOLDED),
}


class Lot(Garage):
    """The reviewed Tiguan and Taos, and a Captiva with three verified, conditional values."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.ltz = self.add("chevrolet-captiva", 2018, "LTZ")
        self.ids = {
            key: self.measured(self.ltz, key, *CONDITIONS[key][:3]) for key in CONDITIONS
        }

    def measured(self, variant: int, key: str, value: float, unit: str, code: str | None) -> int:
        claim = self.claim(variant, key, value, unit, status="verified")
        self.run(
            "UPDATE technical_specification SET measurement_condition = ?, extraction_note = ?,"
            " review_reason = ? WHERE id = ?",
            (code, NOTE, REASON, claim),
        )
        return claim

    def find(self, question: str) -> Retrieval:
        connection = connect_read_only(self.path)
        try:
            return retrieve(connection, question)
        finally:
            connection.close()

    def reply(self, question: str, *texts: str) -> ChatResponse:
        """Answer with the given sentences, each about the next piece of evidence."""

        class Scripted:
            name = "fake"

            def generate(self, *_: object) -> str:
                said = [{"text": t, "evidence_ids": [f"E{n}"]} for n, t in enumerate(texts, 1)]
                return json.dumps({"statements": said})

        return answer_question(self.path, question, Scripted(), record=lambda _: None)


@pytest.fixture
def lot(reviewed_db: Path, tmp_path: Path) -> Lot:
    return Lot(Path(shutil.copy(reviewed_db, tmp_path / "test.db")))


# --- From the database to the answer


@pytest.mark.parametrize(
    ("question", "value", "condition"),
    [
        ("ancho de la Captiva LTZ", "1.849 mm", "sin espejos"),
        ("alto de la Captiva LTZ", "1.727 mm", "sin portaequipajes de techo"),
        ("baúl de la Captiva LTZ", "477 l", FOLDED),
    ],
)
def test_a_condition_travels_with_its_value(
    lot: Lot, question: str, value: str, condition: str
) -> None:
    retrieval = lot.find(question)
    [claim] = retrieval.evidence[0].claims
    assert (claim.value, claim.condition) == (value, condition)
    assert f"{value} ({condition})" in build_messages(question, retrieval)[1]["content"]
    for model in (Model(), None):  # worded by the model, and by the server alone
        reply = (
            answer_question(lot.path, question, model, record=lambda _: None)
            if model
            else lot.reply(question, "nada")
        )
        assert f"{value} ({condition})" in reply.answer
        assert reply.generation.mode == ("model" if model else "fallback")


def test_internal_notes_never_leave(lot: Lot) -> None:
    lot.run("UPDATE evidence_source SET notes = ?", (NOTE,))
    model = Model()
    for question in ("ficha de la Captiva LTZ", "medidas de la Captiva", "ficha del Taos"):
        reply = answer_question(lot.path, question, model, record=lambda _: None)
        assert "PRIVATE" not in reply.model_dump_json()
        assert "1.756" not in reply.answer
    assert model.sent and "PRIVATE" not in "".join(model.sent)
    with TestClient(create_app(lot.path, Model())) as client:
        body = client.post("/api/v1/chat", json={"question": "medidas de la Captiva LTZ"}).text
        queue = client.get("/api/v1/specifications").text
    assert "sin espejos" in body and "PRIVATE" not in body
    assert NOTE in queue  # the reviewer still has it


def test_nothing_is_said_about_a_source_that_states_no_condition(lot: Lot) -> None:
    """The Taos sheet does not say if its width includes the mirrors. Neither do we."""
    [item] = lot.find("ancho del Taos Highline").evidence
    assert item.claims[0].condition is None
    answer = lot.reply("ancho del Taos Highline", "x").answer
    assert "1.841 mm" in answer and "espejos" not in answer


def test_a_pending_value_does_not_reveal_its_condition(lot: Lot) -> None:
    lot.run(
        "UPDATE technical_specification SET review_status = 'unreviewed', reviewed_by = NULL,"
        " reviewed_at = NULL, review_reason = NULL WHERE id = ?",
        (lot.ids["width"],),
    )
    reply = lot.reply("ancho y alto de la Captiva LTZ", "x")
    assert "espejos" not in reply.model_dump_json() and "1.849" not in reply.model_dump_json()


# --- What the model may write


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("La Captiva LTZ 2018 mide 1.849 mm (sin espejos) de ancho.", None),
        ("La Captiva LTZ 2018 mide 1.849 mm de ancho sin espejos.", None),
        ("La Captiva LTZ 2018 mide 1.849 mm de ancho.", "omite la condición"),
        ("La Captiva LTZ 2018 mide 1.849 mm (con espejos) de ancho.", "omite la condición"),
        ("La Captiva LTZ 2018, sin espejos, mide 1.849 mm de ancho.", "omite la condición"),
        ("La Captiva LTZ 2018 no mide 1.849 mm (sin espejos) de ancho.", "niega"),
    ],
)
def test_the_model_cannot_drop_or_change_a_condition(
    lot: Lot, text: str, problem: str | None
) -> None:
    raw = json.dumps({"statements": [{"text": text, "evidence_ids": ["E1"]}]})
    accepted, problems = checks.check_reply(raw, lot.find("ancho de la Captiva LTZ"))
    assert bool(accepted) == (problem is None), problems
    assert (problem or "") in "\n".join(problems)


def test_conditions_cannot_be_swapped_between_values(lot: Lot) -> None:
    found = lot.find("ancho y alto de la Captiva LTZ")
    assert [i.spec_key for i in found.evidence] == ["width", "height"]
    template = (
        "La Captiva LTZ 2018 mide 1.849 mm ({}) de ancho y 1.727 mm ({}) de alto."
    )
    wide, tall = "sin espejos", "sin portaequipajes de techo"
    for first, second, fine in ((wide, tall, True), (tall, wide, False)):
        text = template.format(first, second)
        raw = json.dumps({"statements": [{"text": text, "evidence_ids": ["E1", "E2"]}]})
        assert bool(checks.check_reply(raw, found)[0]) == fine


def test_a_folded_third_row_does_not_prove_that_there_is_one(lot: Lot) -> None:
    raw = json.dumps(
        {
            "statements": [
                {
                    "text": f"La Captiva LTZ 2018 tiene tercera fila y 477 l ({FOLDED}) de baúl.",
                    "evidence_ids": ["E1"],
                }
            ]
        }
    )
    accepted, problems = checks.check_reply(raw, lot.find("baúl de la Captiva LTZ"))
    assert accepted == [] and "third row" in "\n".join(problems)


# --- Comparisons


def test_values_under_different_conditions_are_not_subtracted(lot: Lot) -> None:
    for question in (
        "¿Cuál es más ancho, la Captiva LTZ o el Taos Highline?",
        "¿Cuál tiene más baúl, la Captiva LTZ o el Taos Highline?",
    ):
        answer = lot.reply(question, "x").answer
        assert "Diferencia" not in answer and "mismo valor" not in answer
        assert "No se comparan" in answer and "sin condición registrada" in answer


def test_values_under_the_same_condition_are_compared(lot: Lot) -> None:
    passat = lot.add("volkswagen-passat", 2017, "Highline")
    question = "¿Cuál es más ancho, la Captiva LTZ o el Passat Highline?"
    claim = lot.measured(passat, "width", 1832, "mm", "without_mirrors")
    assert "Diferencia de ancho (sin espejos): 17 mm" in lot.reply(question, "x").answer
    lot.run("UPDATE technical_specification SET value_number = 1849 WHERE id = ?", (claim,))
    assert "Ancho (sin espejos): mismo valor" in lot.reply(question, "x").answer
    lot.run(
        "UPDATE technical_specification SET measurement_condition = NULL WHERE id = ?", (claim,)
    )
    assert "mismo valor" not in lot.reply(question, "x").answer


# --- Storage


def test_the_column_takes_codes_and_not_prose(lot: Lot) -> None:
    update = "UPDATE technical_specification SET measurement_condition = ? WHERE id = ?"
    for text in ("Without the roof rack; ask Ana", "sin espejos", "", "Without"):
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            lot.run(update, (text, lot.ids["width"]))
    connection = connect_read_only(lot.path)
    gap = connection.execute(
        "SELECT id FROM technical_specification WHERE availability = 'missing'"
    ).fetchone()[0]
    connection.close()
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        lot.run(update, ("without_mirrors", gap))


def test_a_value_with_an_unknown_condition_is_held_back(lot: Lot) -> None:
    lot.run(
        "UPDATE technical_specification SET measurement_condition = 'new_code' WHERE id = ?",
        (lot.ids["width"],),
    )
    screened, notes, held = screen_evidence(lot.find("ancho de la Captiva LTZ"))
    assert screened.evidence == () and held == 1 and len(notes) == 1
    assert "1.849" not in lot.reply("ancho de la Captiva LTZ", "x").answer


def test_answers_saved_before_conditions_keep_their_hash() -> None:
    old = {
        "value": "1 mm", "review_status": "verified", "source_id": 1, "source_title": "x",
        "source_url": None, "page_number": 1, "names_no_trim": False,
    }  # fmt: skip
    assert EvidenceClaim.model_validate(old).model_dump(mode="json") == old


@pytest.mark.skipif(
    not all((SPECS_DIR / d.file_name).is_file() for d in DOCUMENTS),
    reason="the research PDFs are local only; see docs/market-research.md",
)
def test_only_printed_conditions_are_read_from_the_sheets() -> None:
    def conditions(document) -> list[dict[str, str]]:
        read = extract_document(SPECS_DIR / document.file_name, document)
        return [{s.key: s.condition for s in v.specs if s.condition} for v in read.variants]

    assert conditions(CAPTIVA) == [{k: v[2] for k, v in CONDITIONS.items()}] * 3
    assert conditions(CRV_LX_2016) == [{}]  # its width is ambiguous
    for document in DOCUMENTS:
        assert set(document.conditions.values()) <= set(MEASUREMENT_CONDITIONS)


# --- Review


def test_the_reviewer_sees_and_records_the_condition(lot: Lot) -> None:
    lot.run(
        "UPDATE technical_specification SET review_status = 'unreviewed', reviewed_by = NULL,"
        " reviewed_at = NULL, review_reason = NULL, extraction_note = NULL,"
        " extraction_method = 'pdf_text' WHERE id = ?",
        (lot.ids["width"],),
    )
    connection = connect(lot.path)
    token = reviewers.issue_token(connection, "Reviewer")
    connection.close()
    with TestClient(create_app(lot.path), headers={"Authorization": f"Bearer {token}"}) as client:

        def width() -> dict:
            queue = client.get("/api/v1/specifications").json()["specifications"]
            return next(s for s in queue if s["id"] == lot.ids["width"])

        shown = width()
        assert shown["condition"] == "sin espejos"
        assert shown["individual_reasons"] == ["It holds only under a condition."]
        sent = {"decision": "verified", "version": shown["version"]}
        address = f"/api/v1/specifications/{shown['id']}/decisions"
        assert client.post(address, json=sent).status_code == 204
        assert width()["history"][0]["value_seen"] == "1849 mm (sin espejos)"


# --- The evaluation


def test_the_evaluation_penalizes_a_missing_condition(lot: Lot) -> None:
    lot.run(
        "UPDATE evidence_source SET url = 'https://example.com/s' WHERE id = 1 AND url IS NULL"
    )
    connection = connect(lot.path)
    url = connection.execute("SELECT url FROM evidence_source ORDER BY id").fetchone()[0]
    case = GoldenCase.model_validate(
        {
            "case_key": "X", "category": "specification_lookup", "split": "calibration",
            "language": "es", "question": "baúl de la Captiva LTZ", "expected_behavior": "answer",
            "variants": [{"model_slug": "chevrolet-captiva", "generation": "x", "trim": "LTZ",
                          "model_year": 2018, "engine": "255 CV", "transmission": "DSG9",
                          "market_code": "AR"}],
            "evidence": [{"role": "fact", "model_slug": "chevrolet-captiva", "trim": "LTZ",
                          "spec_key": "luggage_capacity", "value": "477 l", "source_url": url,
                          "page_number": 1}],
        }
    )  # fmt: skip
    output = runner.generate(lot.path, "X", case.question, Model())
    final = grade(connection, case, output).layers["final"]
    assert not [c for c in final.values() if c.status == "fail"]
    first = output.response.statements[0]
    first.text = first.text.replace(f" ({FOLDED})", "")
    found = grade(connection, case, output).layers["final"]["attribution"].problems
    connection.close()
    assert any("without its measurement condition" in problem for problem in found)
