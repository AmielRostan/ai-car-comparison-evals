import copy
import json
import re
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.config import SPECS_DIR
from app.ingestion.documents import PROFILES, SPEC_KEYS
from app.ingestion.extract import ExtractionError
from app.research import documents as docs
from app.research.__main__ import main
from app.research.claims import extract_document
from app.research.documents import DOCUMENTS
from app.research.listings import save_listings
from app.research.manifest import MANIFEST_PATH, Manifest, load_manifest

SLUGS = {
    "honda-accord", "honda-cr-v", "ford-kuga", "volkswagen-vento-gli", "toyota-rav4",
    "volkswagen-passat", "ford-territory", "chevrolet-captiva", "chevrolet-tracker",
}  # fmt: skip


@pytest.fixture
def raw() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def model(raw: dict, slug: str) -> dict:
    return next(m for m in raw["models"] if m["slug"] == slug)


def rows(path: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


# --- The manifest


def test_manifest_covers_the_nine_requested_models() -> None:
    manifest = load_manifest()
    assert {m.slug for m in manifest.models} == SLUGS
    assert all(source.market == "AR" for m in manifest.models for source in m.sources)


def test_manifest_documents_match_the_import_profiles() -> None:
    sources = {s.id: s for m in load_manifest().models for s in m.sources}
    for document in DOCUMENTS:
        source = sources[document.source_id]
        assert (source.file_name, source.sha256) == (document.file_name, document.sha256)


def test_research_documents_stay_out_of_the_assistants_own_list() -> None:
    assert not {d.file_name for d in DOCUMENTS} & {p.file_name for p in PROFILES}


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"url": "https://autos.mercadolibre.com.ar/ford/kuga/2018/"}, "page of results"),
        ({"url": "https://listado.mercadolibre.com.ar/ford-kuga"}, "page of results"),
        ({"url": "https://www.autocosmos.com.ar/auto/usado/ford/kuga"}, "page of results"),
        ({"advertised_title": "Kuga, anticipo y cuotas"}, "only part of the total"),
        ({"price_basis": "down_payment"}, "full_asking_price"),
        ({"page_kind": "search_snippet"}, "individual_listing"),
        ({"market": "CL"}, "AR"),
        ({"currency": "EUR"}, "USD"),
        ({"asking_price": 0}, "greater than 0"),
        ({"advertised_year": 2012}, "was not requested"),
        ({"candidate_id": "kuga-diesel"}, "unknown candidate"),
        ({"exchange_rate": 1500}, "Extra inputs"),
        ({"review_status": "verified"}, "Extra inputs"),
    ],
)
def test_unsafe_listings_are_refused(raw: dict, change: dict, message: str) -> None:
    model(raw, "ford-kuga")["listings"][0].update(change)
    with pytest.raises(ValidationError, match=message):
        Manifest.model_validate(raw)


def test_other_unsafe_manifests_are_refused(raw: dict) -> None:
    def refused(change, message: str) -> None:
        changed = copy.deepcopy(raw)
        change(changed)
        with pytest.raises(ValidationError, match=message):
            Manifest.model_validate(changed)

    refused(lambda r: model(r, "ford-kuga")["sources"][0].update(market="CO"), "AR")
    refused(lambda r: model(r, "ford-kuga")["sources"][0].pop("sha256"), "SHA-256")
    # A peso advert cannot support a claim about a budget in dollars.
    refused(
        lambda r: model(r, "ford-kuga")["candidates"][0].update(budget="supported"),
        "USD adverts say 'not_determined'",
    )
    refused(
        lambda r: model(r, "toyota-rav4")["candidates"][0].update(evidence="documented"),
        "needs a manufacturer document",
    )
    refused(
        lambda r: model(r, "ford-kuga")["candidates"][1].update(recommended=True), "exactly one"
    )
    refused(
        lambda r: model(r, "ford-kuga")["listings"].append(model(r, "ford-kuga")["listings"][0]),
        "listing appears twice",
    )
    refused(
        lambda r: model(r, "ford-kuga")["rejected"].append(
            {"url": model(r, "ford-kuga")["listings"][0]["url"], "reason": "x"}
        ),
        "both accepted and refused",
    )


# --- Adverts


def test_listings_import_is_pending_and_repeatable(db_path: Path) -> None:
    command = ["import-listings", "--db", str(db_path)]
    assert main(command) == 0
    everything = "SELECT * FROM market_listing", "SELECT * FROM evidence_source"
    first = [rows(db_path, sql) for sql in everything]
    assert main(command) == 0
    assert [rows(db_path, sql) for sql in everything] == first

    expected = [listing for m in load_manifest().models for listing in m.listings]
    assert len(first[0]) == len(first[1]) == len(expected)
    assert rows(
        db_path, "SELECT DISTINCT review_status, variant_match_status FROM market_listing"
    ) == [("unreviewed", "unmatched")]
    stored = rows(
        db_path,
        "SELECT url, asking_price, currency FROM market_listing l"
        " JOIN evidence_source e ON e.id = l.evidence_source_id",
    )
    assert sorted(stored) == sorted((x.url, x.asking_price, x.currency) for x in expected)


def test_leads_and_discarded_adverts_are_never_imported(db_path: Path) -> None:
    assert main(["import-listings", "--db", str(db_path)]) == 0
    stored = {url for (url,) in rows(db_path, "SELECT url FROM evidence_source")}
    for m in load_manifest().models:
        assert not stored & {item.url for item in (*m.leads, *m.rejected)}


def test_a_reviewed_listing_is_not_changed(connection: sqlite3.Connection, raw: dict) -> None:
    save_listings(connection, Manifest.model_validate(raw))
    connection.execute(
        "UPDATE market_listing SET review_status = 'verified', reviewed_by = 'x',"
        " reviewed_at = '2000-01-01' WHERE asking_price = 20485000"
    )
    for listing in model(raw, "ford-kuga")["listings"][:2]:
        listing["asking_price"] += 1
    outcome = save_listings(connection, Manifest.model_validate(raw))
    assert (outcome["kept_reviewed"], outcome["updated"], outcome["inserted"]) == (1, 1, 0)
    prices = {row[0] for row in connection.execute("SELECT asking_price FROM market_listing")}
    assert 20485000 in prices and 24000001 in prices


def test_listings_leave_reviewed_specifications_alone(reviewed_db: Path, tmp_path: Path) -> None:
    path = Path(shutil.copy(reviewed_db, tmp_path / "t.db"))
    tables = ("technical_specification", "vehicle_variant", "specification_decision")
    before = [rows(path, f"SELECT * FROM {table}") for table in tables]
    assert main(["import-listings", "--db", str(path)]) == 0
    assert [rows(path, f"SELECT * FROM {table}") for table in tables] == before


# --- Values read from the sheets


def test_claims_are_refused_in_the_assistants_database(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CAR_DB_PATH", str(db_path))
    assert main(["import-claims", "--db", str(db_path)]) == 1
    assert "their own database" in capsys.readouterr().err
    assert not db_path.exists()


def test_absent_and_altered_documents(
    db_path: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    command = ["import-claims", "--db", str(db_path), "--specs-dir", str(tmp_path)]
    assert main(command) == 0
    assert capsys.readouterr().out.count("skipped, no local copy") == len(DOCUMENTS)
    assert rows(db_path, "SELECT * FROM technical_specification") == []

    altered = tmp_path / DOCUMENTS[0].file_name
    altered.parent.mkdir()
    altered.write_bytes(b"%PDF-1.4 another file")
    assert main(command) == 1
    assert "is not the file" in capsys.readouterr().err


def test_parsers_accept_one_form_and_refuse_the_rest() -> None:
    assert docs.kgfm("23.0").number == 225.6
    assert docs.comma_thousands("cc", "cm³")("3,471").number == 3471
    assert docs.rpm("1.750/2.750").text == "1750-2750"
    assert docs.part(docs.SECOND, docs.MM)("2179 / 1936").number == 1936
    for parser, text in (
        (docs.kgfm, "23"),
        (docs.comma_thousands("cc", "cm³"), "2,4"),
        (docs.part(docs.FIRST, docs.MM), "1838"),
        (docs.yes("x"), "No"),
        (docs.choice({"Delantera": "x"}), "Trasera"),
    ):
        with pytest.raises((ValueError, KeyError)):
            parser(text)


needs_pdfs = pytest.mark.skipif(
    not all((SPECS_DIR / d.file_name).is_file() for d in DOCUMENTS),
    reason="the research PDFs are local only; see docs/market-research.md",
)

# Read from the rendered pages, not from the extractor.
PRINTED = {
    ("honda-accord", "EXL V6"): {"horsepower": 280, "engine_displacement": 3471, "length": 4910},
    ("honda-cr-v", "LX 2WD"): {"horsepower": 175, "length": 4580, "wheelbase": 2620},
    ("honda-cr-v", "EXT AWD"): {"horsepower": 190, "width": 1855, "luggage_capacity": 646},
    ("ford-kuga", "SEL"): {"drivetrain": "front-wheel drive", "torque": 360, "height": 1677},
    ("ford-kuga", "SEL AWD"): {"drivetrain": "all-wheel drive", "luggage_capacity": 456},
    ("ford-kuga", "TITANIUM"): {"drivetrain": "all-wheel drive", "width": 1838},
    ("volkswagen-passat", "Highline"): {"acceleration_0_100": 6.7, "top_speed": 246},
    ("ford-territory", "SEL"): {"horsepower": 143, "seats": 5, "width": 1936},
    ("ford-territory", "TITANIUM"): {"torque_rpm": "1500-4000", "length": 4580},
    ("chevrolet-captiva", "LS 2.4N FWD MT"): {
        "horsepower": 167, "fuel_type": "petrol", "drivetrain": "front-wheel drive"},
    ("chevrolet-captiva", "LT 2.4N AWD MT"): {
        "horsepower": 167, "transmission": "manual", "drivetrain": "all-wheel drive, on demand"},
    ("chevrolet-captiva", "LTZ 2.2D AWD AT"): {
        "horsepower": 184, "fuel_type": "diesel", "torque": 400, "luggage_capacity": 477},
}  # fmt: skip


@needs_pdfs
def test_sheets_give_the_printed_values() -> None:
    found = {}
    for document in DOCUMENTS:
        for variant in extract_document(SPECS_DIR / document.file_name, document).variants:
            assert [spec.key for spec in variant.specs] == list(SPEC_KEYS)
            found[document.model_slug, variant.trim] = {
                spec.key: spec.value.text if spec.value.number is None else spec.value.number
                for spec in variant.specs
                if spec.value
            }
    assert found.keys() == PRINTED.keys()
    for name, values in PRINTED.items():
        assert {key: found[name].get(key) for key in values} == values, name


@needs_pdfs
def test_a_blank_cell_is_refused_not_guessed() -> None:
    """The Captiva table leaves the LT gearbox empty."""
    table = docs.CAPTIVA.tables[0]
    gearbox = docs.TableField("transmission", "Transmisión tipo", docs.n.text)
    careless = replace(docs.CAPTIVA, tables=(replace(table, fields=(*table.fields, gearbox)),))
    with pytest.raises(ExtractionError, match="do not line up"):
        extract_document(SPECS_DIR / docs.CAPTIVA.file_name, careless)


@needs_pdfs
def test_claims_import_is_pending_traceable_and_repeatable(db_path: Path) -> None:
    command = ["import-claims", "--db", str(db_path)]
    assert main(command) == 0
    everything = "SELECT * FROM technical_specification"
    first = rows(db_path, everything)
    assert main(command) == 0
    assert rows(db_path, everything) == first
    assert len(first) == len(PRINTED) * len(SPEC_KEYS)
    assert rows(db_path, "SELECT DISTINCT review_status FROM technical_specification") == [
        ("unreviewed",)
    ]
    assert rows(db_path, "SELECT * FROM vehicle_variant WHERE review_status <> 'unreviewed'") == []
    untraceable = "page_number IS NULL OR source_locator IS NULL OR source_excerpt IS NULL"
    assert (
        rows(
            db_path,
            "SELECT * FROM technical_specification"
            f" WHERE availability = 'documented' AND ({untraceable})",
        )
        == []
    )
    publishers = {p for (p,) in rows(db_path, "SELECT publisher FROM evidence_source")}
    assert publishers == {"Honda", "Ford", "Volkswagen", "General Motors de Argentina"}


# --- The report


def test_report_covers_every_model_and_advert(tmp_path: Path) -> None:
    output = tmp_path / "r.md"
    none = str(tmp_path / "none.db")
    assert main(["report", "--claims-db", none, "--output", str(output)]) == 0
    text = output.read_text(encoding="utf-8")
    manifest = load_manifest()
    assert re.findall(r"^## (.+)$", text, re.MULTILINE)[2:] == [m.name for m in manifest.models]
    for m in manifest.models:
        for item in (*m.listings, *m.leads, *m.rejected, *m.sources):
            assert item.url in text


def test_invalid_manifest_stops_the_command(
    db_path: Path, tmp_path: Path, raw: dict, capsys: pytest.CaptureFixture[str]
) -> None:
    raw["models"][0]["candidates"] = []
    broken = tmp_path / "m.json"
    broken.write_text(json.dumps(raw), encoding="utf-8")
    assert main(["--manifest", str(broken), "import-listings", "--db", str(db_path)]) == 1
    assert "error:" in capsys.readouterr().err
    assert not db_path.exists()
