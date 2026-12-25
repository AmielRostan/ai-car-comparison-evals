import json
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from app.db.database import connect
from app.ingestion import normalize
from app.config import SPECS_DIR
from app.ingestion.__main__ import main
from app.ingestion.documents import PROFILES, SPEC_KEYS, TAOS_2023, TIGUAN_ALLSPACE_2018
from app.ingestion.extract import (
    ExtractedDocument,
    ExtractionError,
    assign_to_columns,
    extract,
    read_row,
)
from app.ingestion.pdf_text import PdfText, read_pdf

TAOS_PATH = SPECS_DIR / TAOS_2023.file_name
TIGUAN_PATH = SPECS_DIR / TIGUAN_ALLSPACE_2018.file_name

# Read by eye from the rendered pages, independently of the parser.
TIGUAN_14 = {
    "horsepower": 150,
    "torque": 250.1,
    "torque_rpm": "1500-3500",
    "engine_displacement": 1395,
    "engine_cylinders": 4,
    "fuel_type": "petrol",
    "transmission": "DSG, 6-speed",
    "drivetrain": "4MOTION not available",
    "acceleration_0_100": 9.5,
    "top_speed": 200,
    "third_row": "yes",
}
TIGUAN_20 = {
    "horsepower": 220,
    "torque": 319.7,
    "torque_rpm": "1500-3940",
    "engine_displacement": 1984,
    "engine_cylinders": 4,
    "fuel_type": "petrol",
    "transmission": "DSG, 7-speed",
    "drivetrain": "all-wheel drive (4MOTION)",
    "acceleration_0_100": 6.8,
    "top_speed": 223,
    "third_row": "yes",
}
TAOS = {
    "horsepower": 150,
    "torque": 250,
    "torque_rpm": "1400-3800",
    "engine_name": "250 TSI",
    "engine_displacement": 1398,
    "engine_cylinders": 4,
    "fuel_type": "petrol",
    "transmission": "Tiptronic, 6-speed",
    "length": 4468,
    "width": 1841,
    "height": 1624,
    "wheelbase": 2681,
    "luggage_capacity": 498,
    "fuel_consumption_combined": 7.5,
    "fuel_consumption_urban": 9.9,
    "fuel_consumption_extra_urban": 6,
}


@pytest.fixture(scope="module", autouse=True)
def parse_each_file_once() -> Iterator[None]:
    """Parsing dominates the run time, so reuse it for byte-identical files."""
    parsed: dict[bytes, PdfText] = {}

    def cached(path: Path) -> PdfText:
        content = path.read_bytes()
        if content not in parsed:
            parsed[content] = read_pdf(path)
        return parsed[content]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.ingestion.extract.read_pdf", cached)
        yield


@pytest.fixture(scope="module")
def tiguan() -> ExtractedDocument:
    return extract(TIGUAN_PATH, TIGUAN_ALLSPACE_2018)


@pytest.fixture(scope="module")
def taos() -> ExtractedDocument:
    return extract(TAOS_PATH, TAOS_2023)


def documented(document: ExtractedDocument) -> dict[str, dict[str, object]]:
    return {
        variant.trim: {
            s.key: s.value.text if s.value.number is None else s.value.number
            for s in variant.specs
            if s.value
        }
        for variant in document.variants
    }


def run(tmp_path: Path, *extra: str) -> int:
    return main(["--db", str(tmp_path / "t.db"), "--report", str(tmp_path / "r.md"), *extra])


def dump(tmp_path: Path) -> dict[str, list[tuple]]:
    connection = connect(tmp_path / "t.db")
    try:
        return {
            table: [tuple(row) for row in connection.execute(f"SELECT * FROM {table} ORDER BY id")]
            for table in ("evidence_source", "vehicle_variant", "technical_specification")
        }
    finally:
        connection.close()


def test_tiguan_values_belong_to_the_right_trim(tiguan: ExtractedDocument) -> None:
    assert documented(tiguan) == {
        "Trendline": TIGUAN_14,
        "Comfortline": TIGUAN_20,
        "Highline": TIGUAN_20,
    }


def test_taos_values(taos: ExtractedDocument) -> None:
    assert documented(taos) == {
        "Comfortline AT": TAOS,
        "Highline AT": TAOS,
        "Highline Bi Tono": TAOS,
    }


def test_variant_identities(tiguan: ExtractedDocument, taos: ExtractedDocument) -> None:
    assert [(v.model_year, v.engine, v.transmission) for v in tiguan.variants] == [
        (2018, "1.395 cm³, 150 CV", "DSG (6)"),
        (2018, "1.984 cm³, 220 CV", "DSG (7)"),
        (2018, "1.984 cm³, 220 CV", "DSG (7)"),
    ]
    assert {(v.model_year, v.engine, v.transmission) for v in taos.variants} == {
        (2023, "250 TSI, 150 CV", "Tiptronic de 6 velocidades")
    }


def test_superseded_hidden_text_is_ignored() -> None:
    page = read_pdf(TAOS_PATH).pages[1]
    text = "".join(c.text for c in page.chars)
    assert "Noviembre 2022" in text and "Highline Bi Tono" in text
    assert "Mayo" not in text and "Hero" not in text
    assert page.hidden_char_count > 0


def test_every_value_is_cited_and_every_gap_is_explained(
    tiguan: ExtractedDocument, taos: ExtractedDocument
) -> None:
    for variant in (*tiguan.variants, *taos.variants):
        assert [s.key for s in variant.specs] == list(SPEC_KEYS)
        for spec in variant.specs:
            if spec.value:
                assert spec.page and spec.locator and spec.method
                assert spec.value.original_text in spec.excerpt
            else:
                assert spec.note and spec.page is None


def test_taos_label_displacement_is_a_separate_claim(
    tiguan: ExtractedDocument, taos: ExtractedDocument
) -> None:
    assert all(v.conflicting == () for v in tiguan.variants)
    for variant in taos.variants:
        [claim] = variant.conflicting
        assert (claim.key, claim.value.number) == ("engine_displacement", 1395)
        assert (claim.page, claim.method) == (3, "image_transcription")


def test_columns_are_assigned_by_position() -> None:
    edges = (0.0, 100.0, 200.0, 300.0)
    assert assign_to_columns([150], edges) == [0, 0, 0]
    assert assign_to_columns([50, 200], edges) == [0, 1, 1]
    assert assign_to_columns([100, 250], edges) == [0, 0, 1]
    assert assign_to_columns([50, 150, 250], edges) == [0, 1, 2]
    with pytest.raises(ExtractionError):  # a value for one trim is not spread to the others
        assign_to_columns([250], edges)
    with pytest.raises(ExtractionError):
        assign_to_columns([50, 150], edges)


def test_unknown_row_is_an_error() -> None:
    page = read_pdf(TIGUAN_PATH).pages[0]
    with pytest.raises(ExtractionError, match="found 0"):
        read_row(page, "Largo (mm)", TIGUAN_ALLSPACE_2018.column_edges)


@pytest.mark.parametrize(
    ("raw", "expected"), [("1.395", 1395), ("9,5", 9.5), ("150", 150), ("1.234,5", 1234.5)]
)
def test_argentine_numbers(raw: str, expected: float) -> None:
    assert normalize.parse_number(raw) == expected


@pytest.mark.parametrize("raw", ["", "-", "1.39", "9.5", "150 CV"])
def test_unexpected_numbers_are_refused(raw: str) -> None:
    with pytest.raises(ValueError):
        normalize.parse_number(raw)


def test_torque_keeps_the_original_unit() -> None:
    value = normalize.torque("25,5 / 1.500-3.500")
    assert (value.original_text, value.original_unit) == ("25,5", "kgfm")
    assert (value.number, value.unit) == (250.1, "Nm")
    assert normalize.torque_rpm("25,5 / 1.500-3.500").original_text == "1.500-3.500"


def test_import_is_pending_and_traceable(tmp_path: Path) -> None:
    assert run(tmp_path) == 0
    connection = connect(tmp_path / "t.db")
    rows = connection.execute(
        """
        SELECT s.*, e.file_name, e.url FROM technical_specification s
        JOIN evidence_source e ON e.id = s.evidence_source_id
        """
    ).fetchall()
    variants = connection.execute("SELECT * FROM vehicle_variant").fetchall()
    connection.close()
    assert len(variants) == 6
    assert len(rows) == 6 * len(SPEC_KEYS) + 3  # the second Taos displacement claim
    assert {r["review_status"] for r in (*rows, *variants)} == {"unreviewed"}
    assert {v["officially_sold"] for v in variants} == {"unknown"}
    assert {r["file_name"] for r in rows} == {p.file_name for p in PROFILES}
    for row in rows:
        assert row["extracted_at"]
        if row["availability"] == "documented":
            assert row["page_number"] and row["source_excerpt"] and row["original_text"]
        else:
            assert row["value_text"] is None and row["value_number"] is None


def test_repeated_import_changes_nothing(tmp_path: Path) -> None:
    run(tmp_path)
    before = dump(tmp_path)
    assert run(tmp_path) == 0
    assert dump(tmp_path) == before


def edit(tmp_path: Path, assignment: str) -> None:
    connection = connect(tmp_path / "t.db")
    with connection:
        connection.execute(
            f"UPDATE technical_specification SET {assignment}"
            " WHERE id = (SELECT min(id) FROM technical_specification)"
        )
    connection.close()


def test_reimport_repairs_pending_but_not_reviewed_records(tmp_path: Path) -> None:
    run(tmp_path)
    edit(tmp_path, "value_number = 1")
    run(tmp_path)
    connection = connect(tmp_path / "t.db")
    first = connection.execute("SELECT * FROM technical_specification ORDER BY id").fetchone()
    connection.close()
    assert (first["spec_key"], first["value_number"]) == ("horsepower", 150)

    edit(
        tmp_path,
        "value_number = 1, review_status = 'verified', reviewed_by = 'tester',"
        " reviewed_at = '2000-01-01'",
    )
    reviewed = dump(tmp_path)
    run(tmp_path)
    assert dump(tmp_path) == reviewed
    report = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "1 verified" in report and "✅" in report


def copy_specs(tmp_path: Path) -> Path:
    return Path(shutil.copytree(SPECS_DIR, tmp_path / "specs"))


def test_source_url_can_be_added_later(tmp_path: Path) -> None:
    specs = copy_specs(tmp_path)
    provenance = json.loads((specs / "sources.json").read_text(encoding="utf-8"))
    for entry in provenance.values():
        entry["source_url"] = None
    (specs / "sources.json").write_text(json.dumps(provenance), encoding="utf-8")
    assert run(tmp_path, "--specs-dir", str(specs)) == 0
    assert "**not recorded**" in (tmp_path / "r.md").read_text(encoding="utf-8")
    provenance["taos_2023.pdf"]["source_url"] = "https://example.invalid/taos.pdf"
    (specs / "sources.json").write_text(json.dumps(provenance), encoding="utf-8")
    assert run(tmp_path, "--specs-dir", str(specs)) == 0
    connection = connect(tmp_path / "t.db")
    urls = [r["url"] for r in connection.execute("SELECT url FROM evidence_source ORDER BY id")]
    connection.close()
    assert urls == [None, "https://example.invalid/taos.pdf"]


@pytest.mark.parametrize("problem", ["missing", "not a PDF", "not the file"])
def test_bad_input_imports_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], problem: str
) -> None:
    specs = copy_specs(tmp_path)
    pdf = specs / TAOS_2023.file_name
    if problem == "missing":
        pdf.unlink()
    elif problem == "not a PDF":
        pdf.write_bytes(b"<html>")
    else:
        pdf.write_bytes(pdf.read_bytes() + b"\n")
    assert run(tmp_path, "--specs-dir", str(specs)) == 1
    assert problem in capsys.readouterr().err
    assert not (tmp_path / "t.db").exists()


def test_check_writes_nothing(tmp_path: Path) -> None:
    assert run(tmp_path, "--check") == 0
    assert list(tmp_path.iterdir()) == []


def test_report_lists_conflicts_gaps_and_pages(tmp_path: Path) -> None:
    run(tmp_path)
    report = (tmp_path / "r.md").read_text(encoding="utf-8")
    assert "0 verified" in report
    assert "https://www.volkswagen.com.ar/" in report
    assert "1398 cm³ ⏳ / 1395 cm³ ⏳" in report
    assert "never a seat count" in report


def test_missing_records_cannot_carry_values(tmp_path: Path) -> None:
    run(tmp_path)
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        edit(tmp_path, "availability = 'missing'")
