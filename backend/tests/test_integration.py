"""Research claims entering the main database, and vehicles that share trim names.

The documents here are made up so that the tests run without the research PDFs. The last test
uses the real ones when they are present.
"""

import json
import shutil
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import reviewers
from app.chat import checks, vehicles
from app.chat.guardrails import _is_known_value, screen_evidence
from app.chat.retrieval import Retrieval, retrieve
from app.chat.vocabulary import CatalogVariant
from app.config import SPECS_DIR
from app.db.database import connect, connect_read_only, init_db
from app.ingestion.documents import SPEC_KEYS
from app.ingestion.extract import ExtractedDocument, ExtractedSpec, ExtractedVariant
from app.ingestion.normalize import Value
from app.main import create_app
from app.research import documents as docs
from app.research import integrate
from app.research.__main__ import main
from app.research.claims import _as_profile, save_claims
from app.research.documents import DOCUMENTS, ResearchDocument
from app.research.integrate import Plan, apply_plan, build_plan, check_listings
from app.research.integration_report import build_integration_report
from app.research.listings import save_listings
from app.research.manifest import load_manifest
from app.wording import SPANISH_WORDING

# The same trims in two models, and Highline, which the Tiguan and the Taos have too.
KUGA = replace(docs.KUGA, year_printed=True, trims=("SEL", "SEL AWD", "TITANIUM"))
TERRITORY = replace(docs.TERRITORY, year_printed=True)
PASSAT = replace(docs.PASSAT, year_printed=True)
FAKE = (KUGA, TERRITORY, PASSAT)
POWER = {
    ("ford-kuga", "SEL"): 240,
    ("ford-kuga", "SEL AWD"): 241,
    ("ford-kuga", "TITANIUM"): 242,
    ("ford-territory", "SEL"): 143,
    ("ford-territory", "TITANIUM"): 144,
    ("volkswagen-passat", "Highline"): 221,
}


def read(path: Path, document: ResearchDocument) -> ExtractedDocument:
    def variant(trim: str) -> ExtractedVariant:
        power = POWER[document.model_slug, trim]
        found = {
            "horsepower": Value(str(power), "CV", number=float(power), unit="CV"),
            "transmission": Value("Automática", text="automatic"),
        }
        specs = tuple(
            ExtractedSpec(key, found[key], "pdf_text", 1, f"column '{trim}'", key, f"note {key}")
            if key in found
            else ExtractedSpec(key, None, note="not given")
            for key in SPEC_KEYS
        )
        return ExtractedVariant(
            document.model_year, f"2.0, {power} CV", "Automática", trim, specs
        )

    return ExtractedDocument(_as_profile(document), tuple(map(variant, document.trims)))


class Bench:
    """A research database, a main database and a folder with the documents."""

    def __init__(self, folder: Path, main_db: Path) -> None:
        self.main = Path(shutil.copy(main_db, folder / "main.db"))
        self.claims = folder / "claims.db"
        self.specs = folder / "specs"
        self.manifest = load_manifest()
        init_db(self.claims)
        sources = {s.id: s for m in self.manifest.models for s in m.sources}
        connection = connect(self.claims)
        with connection:
            for document in FAKE:
                path = self.specs / document.file_name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                save_claims(
                    connection,
                    read(path, document),
                    sources[document.source_id],
                    captured_at="2026-12-25",
                    extracted_at="2026-12-25T10:00:00+00:00",
                )
        connection.close()

    def plan(self, documents: tuple[ResearchDocument, ...] = FAKE) -> Plan:
        claims, target = connect_read_only(self.claims), connect_read_only(self.main)
        try:
            return build_plan(
                claims, target, self.manifest, self.specs, documents=documents, read=read
            )
        finally:
            claims.close()
            target.close()

    def run(self, documents: tuple[ResearchDocument, ...] = FAKE) -> dict[str, int]:
        plan = self.plan(documents)
        connection = connect(self.main)
        try:
            with connection:
                return dict(apply_plan(connection, plan))
        finally:
            connection.close()

    def execute(self, path: Path, sql: str) -> None:
        connection = connect(path)
        with connection:
            connection.execute(sql)
        connection.close()

    def verify(self, slug: str) -> None:
        self.execute(
            self.main,
            "UPDATE technical_specification SET review_status = 'verified', reviewed_by = 'x',"
            " reviewed_at = '2000-01-01' WHERE availability = 'documented' AND vehicle_variant_id"
            " IN (SELECT v.id FROM vehicle_variant v JOIN vehicle_model m"
            f" ON m.id = v.vehicle_model_id WHERE m.slug = '{slug}')",
        )

    def ask(self, question: str) -> Retrieval:
        connection = connect_read_only(self.main)
        try:
            return retrieve(connection, question)
        finally:
            connection.close()

    def named(self, question: str) -> list[str]:
        found = self.ask(question)
        return [v.label for v in found.variants(found.request.variant_ids)]


@pytest.fixture
def bench(reviewed_db: Path, tmp_path: Path) -> Bench:
    return Bench(tmp_path, reviewed_db)


def rows(path: Path, sql: str) -> list[tuple]:
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def why(plan: Plan, slug: str) -> set[tuple[str, ...]]:
    return {c.reasons for c in plan.claims if c.identity.model_slug == slug}


# --- What is imported


def test_import_is_unreviewed_and_repeatable(bench: Bench) -> None:
    first = bench.run()
    assert first == {"inserted": 6 * len(SPEC_KEYS)}
    tables = ("technical_specification", "evidence_source", "vehicle_variant")
    stored = [rows(bench.main, f"SELECT * FROM {t} ORDER BY id") for t in tables]
    assert bench.run() == {"unchanged": 6 * len(SPEC_KEYS)}
    assert [rows(bench.main, f"SELECT * FROM {t} ORDER BY id") for t in tables] == stored
    assert rows(
        bench.main,
        "SELECT DISTINCT s.review_status, s.reviewed_by, v.review_status, e.review_status"
        " FROM technical_specification s JOIN vehicle_variant v ON v.id = s.vehicle_variant_id"
        " JOIN evidence_source e ON e.id = s.evidence_source_id WHERE v.id > 6",
    ) == [("unreviewed", None, "unreviewed", "unreviewed")]


def test_import_keeps_everything_the_claim_came_with(bench: Bench) -> None:
    bench.run()
    sql = """
        SELECT m.slug, v.generation, v.model_year, v.engine, v.transmission, v.trim_name,
               v.market_code, s.spec_key, s.availability, s.value_text, s.value_number, s.unit,
               s.original_text, s.original_unit, s.page_number, s.source_locator,
               s.source_excerpt, s.extraction_method, s.extraction_note, s.extracted_at,
               s.evidence_market_code, e.url, e.file_name, e.content_sha256, e.publisher,
               e.captured_at, e.notes
        FROM technical_specification s JOIN evidence_source e ON e.id = s.evidence_source_id
        JOIN vehicle_variant v ON v.id = s.vehicle_variant_id
        JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE e.file_name LIKE 'research/%' ORDER BY 1, 6, 8
    """
    assert rows(bench.main, sql) == rows(bench.claims, sql) != []


def test_each_claim_keeps_its_own_source(bench: Bench) -> None:
    """Kuga SEL and Territory SEL must never share a value or a document."""
    bench.run()
    found = rows(
        bench.main,
        "SELECT m.slug, v.trim_name, s.value_number, e.content_sha256"
        " FROM technical_specification s JOIN evidence_source e ON e.id = s.evidence_source_id"
        " JOIN vehicle_variant v ON v.id = s.vehicle_variant_id"
        " JOIN vehicle_model m ON m.id = v.vehicle_model_id"
        " WHERE s.spec_key = 'horsepower' AND v.id > 6",
    )
    hashes = {d.model_slug: d.sha256 for d in FAKE}
    assert {(slug, trim): (value, sha) for slug, trim, value, sha in found} == {
        name: (power, hashes[name[0]]) for name, power in POWER.items()
    }


def test_human_decisions_and_existing_records_stand(bench: Bench) -> None:
    bench.run()
    connection = connect(bench.main)
    auth = {"Authorization": f"Bearer {reviewers.issue_token(connection, 'Reviewer')}"}
    connection.close()
    with TestClient(create_app(bench.main)) as client:
        queue = client.get("/api/v1/specifications").json()
        kuga = next(v["id"] for v in queue["variants"] if v["model_slug"] == "ford-kuga")
        for spec, decision in zip(
            [s for s in queue["specifications"] if s["variant_id"] == kuga],
            ("verified", "rejected"),
            strict=True,
        ):
            sent = {"decision": decision, "version": spec["version"], "reason": "checked"}
            url = f"/api/v1/specifications/{spec['id']}/decisions"
            assert client.post(url, json=sent, headers=auth).status_code == 204
    tables = ("technical_specification", "specification_decision", "vehicle_variant", "reviewer")
    before = [rows(bench.main, f"SELECT * FROM {t} ORDER BY id") for t in tables]
    assert len(before[1]) == 2
    bench.run()
    assert [rows(bench.main, f"SELECT * FROM {t} ORDER BY id") for t in tables] == before


def test_verified_tiguan_and_taos_are_not_touched(bench: Bench) -> None:
    sql = "SELECT * FROM technical_specification WHERE vehicle_variant_id <= 6 ORDER BY id"
    before = rows(bench.main, sql)
    bench.run()
    assert rows(bench.main, sql) == before


def test_a_decision_made_in_the_research_database_is_not_carried_over(bench: Bench) -> None:
    for status, trim in (("verified", 240), ("rejected", 241)):
        bench.execute(
            bench.claims,
            f"UPDATE technical_specification SET review_status = '{status}', reviewed_by = 'x',"
            f" reviewed_at = '2000-01-01' WHERE value_number = {trim}",
        )
    bench.run()
    assert rows(
        bench.main,
        "SELECT value_number, review_status FROM technical_specification"
        " WHERE spec_key = 'horsepower' AND value_number IN (240, 241)",
    ) == [(240, "unreviewed")]


# --- What stays out


def test_an_assumed_year_keeps_the_whole_sheet_out(bench: Bench) -> None:
    plan = bench.plan((replace(KUGA, year_printed=False), TERRITORY, PASSAT))
    assert why(plan, "ford-kuga") == {(integrate.NO_PRINTED_YEAR,)}
    assert why(plan, "ford-territory") == {()}


def test_an_unclear_field_stays_out_alone(bench: Bench) -> None:
    documents = (replace(KUGA, unclear={"horsepower": "unclear"}), TERRITORY, PASSAT)
    held = [c for c in bench.plan(documents).claims if not c.moves]
    assert {(c.identity.model_slug, c.spec_key) for c in held} == {("ford-kuga", "horsepower")}
    bench.run(documents)
    assert not rows(bench.main, "SELECT 1 FROM technical_specification WHERE value_number = 240")


def test_unproven_sources_stay_out(bench: Bench) -> None:
    (bench.specs / KUGA.file_name).unlink()
    bench.execute(
        bench.claims,
        "UPDATE evidence_source SET url = 'https://example.com/x.pdf'"
        f" WHERE file_name = '{TERRITORY.file_name}'",
    )
    plan = bench.plan((KUGA, TERRITORY))
    assert why(plan, "ford-kuga") == {(integrate.NO_FILE,)}
    assert why(plan, "ford-territory") == {(integrate.OTHER_ADDRESS,)}
    assert why(plan, "volkswagen-passat") == {(integrate.NO_DOCUMENT,)}
    assert plan.batches == ()


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ("UPDATE technical_specification SET value_number = 999 WHERE value_number = 240",
         integrate.NOT_IN_THE_FILE),
        ("UPDATE technical_specification SET page_number = 9 WHERE value_number = 240",
         integrate.NOT_IN_THE_FILE),
        ("UPDATE vehicle_variant SET trim_name = 'TREND' WHERE trim_name = 'SEL'",
         integrate.OTHER_IDENTITY),
        ("UPDATE vehicle_variant SET model_year = 2019 WHERE trim_name = 'SEL'",
         integrate.OTHER_IDENTITY),
        ("UPDATE vehicle_variant SET engine = '1.5' WHERE trim_name = 'SEL'",
         integrate.OTHER_IDENTITY),
    ],
)  # fmt: skip
def test_claims_that_do_not_match_their_file_stay_out(
    bench: Bench, change: str, reason: str
) -> None:
    bench.execute(bench.claims, change)
    held = [c for c in bench.plan().claims if not c.moves]
    assert held and {c.reasons for c in held} == {(reason,)}


def test_one_car_described_in_two_ways_is_a_collision(bench: Bench) -> None:
    bench.execute(
        bench.main,
        "INSERT INTO vehicle_variant (vehicle_model_id, generation, model_year, engine,"
        " transmission, trim_name) SELECT id, 'second', 2017, 'EcoBoost', 'AT', 'sel'"
        " FROM vehicle_model WHERE slug = 'ford-kuga'",
    )
    held = [c for c in bench.plan().claims if not c.moves]
    # Not the Territory SEL, another model, nor the Kuga SEL AWD, another trim.
    assert {(c.identity.model_slug, c.identity.trim) for c in held} == {("ford-kuga", "SEL")}
    assert all("EcoBoost" in c.reasons[0] for c in held)


# --- Adverts


def test_adverts_are_checked_but_never_linked(bench: Bench) -> None:
    connection = connect(bench.main)
    with connection:
        save_listings(connection, bench.manifest)
    bench.run()
    links = check_listings(connection, bench.manifest, "ford-kuga")
    assert (links.total, links.linked, links.problems) == (5, 0, ())
    with connection:  # what a careless match by trim name would leave behind
        connection.execute(
            "UPDATE market_listing SET variant_match_status = 'probable', advertised_year = 2018,"
            " vehicle_variant_id = (SELECT id FROM vehicle_variant WHERE trim_name = 'SEL AWD')"
            " WHERE id = (SELECT min(l.id) FROM market_listing l JOIN vehicle_model m"
            " ON m.id = l.vehicle_model_id WHERE m.slug = 'ford-kuga')"
        )
    links = check_listings(connection, bench.manifest, "ford-kuga")
    assert links.linked == 1 and "another year" in links.problems[0]
    connection.close()


# --- Report


def test_report_accounts_for_every_claim(bench: Bench) -> None:
    documents = (replace(KUGA, year_printed=False), TERRITORY, PASSAT)
    plan = bench.plan(documents)
    bench.run(documents)
    connection = connect_read_only(bench.main)
    text = build_integration_report(plan, connection, bench.manifest)
    connection.close()
    assert "| Ford Kuga | 6 | 0 | 6 | 0 | 57 |" in text
    assert "| Ford Territory | 4 | 4 | 0 | 38 | 0 |" in text
    assert "| Toyota RAV4 | 0 | 0 | 0 | 0 | 0 |" in text
    assert "| **Total** | 12 | 6 | 6 | 57 | 57 |" in text
    assert integrate.NO_PRINTED_YEAR in text


# --- What the assistant does with them


QUESTIONS = (
    "¿Cuál tiene más potencia?",
    "potencia del Tiguan Highline",
    "potencia y caja del Taos",
    "potencia del Kuga SEL",
)


def test_unreviewed_vehicles_change_no_answer(bench: Bench) -> None:
    before = [bench.ask(question) for question in QUESTIONS]
    bench.run()
    assert [bench.ask(question) for question in QUESTIONS] == before
    assert before[-1].request.not_covered == ("Kuga SEL",)
    assert before[-1].evidence == ()


@pytest.mark.parametrize("reviewed", [False, True])
def test_a_trim_shared_by_models_never_moves_between_them(bench: Bench, reviewed: bool) -> None:
    bench.run()
    if reviewed:
        for slug in ("ford-kuga", "volkswagen-passat"):
            bench.verify(slug)
    expected = {
        "potencia del Passat Highline": ["Passat Highline 2017"],
        "potencia del Kuga SEL": ["Kuga SEL 2017"],
        "potencia del Kuga 2017 SEL AWD": ["Kuga SEL AWD 2017"],
        "potencia de la Titanium de la Ford Kuga": ["Kuga TITANIUM 2017"],
    }
    for question, labels in expected.items():
        assert bench.named(question) == (labels if reviewed else [])
    # The Territory is never reviewed here, although the Kuga has the same trims.
    territory = bench.ask("potencia de la Territory Titanium")
    assert territory.request.variant_ids == ()
    assert territory.request.not_covered == ("Territory Titanium",)
    assert bench.named("potencia del Taos Highline") == ["Taos Highline AT 2023"]


@pytest.mark.parametrize("trim", ["Highline", "LTZ", "SEL", "Titanium", "Trendline"])
def test_a_trim_without_a_model_names_no_vehicle(bench: Bench, trim: str) -> None:
    bench.run()
    bench.verify("ford-kuga")
    for question in (f"¿Qué potencia tiene la {trim}?", f"potencia del Golf {trim}"):
        found = bench.ask(question)
        assert found.evidence == ()
        assert found.request.trims_alone == (trim.upper() if len(trim) < 4 else trim,)


def test_years_and_twins_are_told_apart() -> None:
    def variant(number: int, year: int, trim: str) -> CatalogVariant:
        return CatalogVariant(number, "Honda", "CR-V", year, trim)

    catalog = vehicles.tell_apart(
        [variant(1, 2016, "LX 2WD"), variant(2, 2018, "LX 2WD"), variant(3, 2018, "LX 2WD")],
        ["2.4, CVT", "2.4, CVT", "1.5, CVT"],
    )
    assert [v.trim for v in catalog] == ["LX 2WD", "LX 2WD [2.4, CVT]", "LX 2WD [1.5, CVT]"]

    def ids(text: str) -> set[int]:
        found = vehicles.find_mentions(vehicles.canonical(text), catalog)
        return set().union(*(m.variant_ids for m in found))

    assert ids("CRV LX 2016") == {1}
    assert ids("CR-V 2018 LX") == {2, 3}
    assert ids("CR-V LX") == {1, 2, 3}
    assert ids("CR-V EXL 2016") == set()


def test_shortened_trims_must_not_contradict_the_full_name() -> None:
    names = ("LS 2.4N FWD MT", "LT 2.4N AWD MT", "LTZ 2.2D AWD AT")
    captiva = [CatalogVariant(i, "Chevrolet", "Captiva", 2018, t) for i, t in enumerate(names)]
    for stated, expected in (
        ("ltz", {2}), ("lt", {1}), ("lt 4x4", {1}), ("ls", {0}),
        ("ltz mt", set()), ("ls awd", set()), ("premier", set()),
    ):  # fmt: skip
        assert vehicles.match_trim(stated, captiva) == expected, stated
    assert vehicles.TRIM.search("baul de 498 lt") is None
    assert vehicles.TRIM.search("captiva 2018 lt")[0] == "lt"


@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("El Kuga SEL AWD 2017 tiene 241 CV.", True),
        ("El Kuga SEL 2017 tiene 241 CV.", False),
        ("El Kuga TITANIUM 2017 tiene 241 CV.", False),
        ("El Territory SEL AWD tiene 241 CV.", False),
    ],
)
def test_a_statement_cannot_move_a_value_to_another_trim(
    bench: Bench, text: str, accepted: bool
) -> None:
    bench.run()
    bench.verify("ford-kuga")
    found = bench.ask("potencia del Kuga SEL AWD y del Kuga SEL")
    [fact] = [i for i in found.evidence if i.claims[0].value == "241 CV"]
    raw = json.dumps({"statements": [{"text": text, "evidence_ids": [fact.id]}]})
    assert bool(checks.check_reply(raw, found)[0]) == accepted


def test_a_value_without_a_number_is_still_checked(bench: Bench) -> None:
    """'Automática' has nothing to pair with a trim, so it must hold for every one named."""
    bench.run()
    bench.verify("ford-kuga")
    bench.verify("ford-territory")
    found = bench.ask("caja del Kuga SEL y del Territory SEL")
    fact = next(i for i in found.evidence if len(i.variant_ids) == 1)
    owner = found.variants(fact.variant_ids)[0].model
    for model in ("Kuga", "Territory"):
        text = f"El {model} SEL tiene caja automática."
        raw = json.dumps({"statements": [{"text": text, "evidence_ids": [fact.id]}]})
        assert bool(checks.check_reply(raw, found)[0]) == (model == owner)


def test_research_values_have_spanish_wording_and_a_title(bench: Bench) -> None:
    bench.run()
    bench.verify("ford-kuga")
    screened, held_back, changed = screen_evidence(bench.ask("caja y potencia del Kuga SEL"))
    assert (held_back, changed) == ([], 0)
    assert screened.evidence[0].claims[0].source_title == KUGA.title
    assert all(_is_known_value(wording) for wording in SPANISH_WORDING.values())


# --- The review API


def test_review_queue_lists_every_model_and_exact_variants(bench: Bench) -> None:
    bench.run((KUGA, TERRITORY))
    with TestClient(create_app(bench.main)) as client:
        queue = client.get("/api/v1/specifications").json()
    assert len(queue["models"]) == 11
    with_evidence = {v["model_slug"] for v in queue["variants"]}
    assert with_evidence == {
        "volkswagen-tiguan-allspace", "volkswagen-taos", "ford-kuga", "ford-territory",
    }  # fmt: skip
    sel = [v for v in queue["variants"] if v["trim"] == "SEL"]
    assert {(v["model_slug"], v["model_year"], v["engine"]) for v in sel} == {
        ("ford-kuga", 2017, "2.0, 240 CV"),
        ("ford-territory", 2020, "2.0, 143 CV"),
    }
    source = next(s for s in queue["sources"] if s["file_name"] == KUGA.file_name)
    assert (source["publisher"], source["content_sha256"], source["market_code"]) == (
        "Ford", KUGA.sha256, "AR",
    )  # fmt: skip


# --- The command


def test_the_command_refuses_the_same_file_and_can_only_check(
    bench: Bench, capsys: pytest.CaptureFixture[str]
) -> None:
    same = ["integrate", "--db", str(bench.claims), "--claims-db", str(bench.claims)]
    assert main(same) == 1
    before = bench.main.read_bytes()
    check = ["integrate", "--db", str(bench.main), "--claims-db", str(bench.claims),
             "--specs-dir", str(bench.specs.with_name("none")), "--check"]  # fmt: skip
    assert main(check) == 0
    assert "Nothing was written" in capsys.readouterr().out
    assert bench.main.read_bytes() == before


@pytest.mark.skipif(
    not all((SPECS_DIR / d.file_name).is_file() for d in DOCUMENTS),
    reason="the research PDFs are local only; see docs/market-research.md",
)
def test_real_sheets(reviewed_db: Path, tmp_path: Path) -> None:
    target = Path(shutil.copy(reviewed_db, tmp_path / "main.db"))
    claims, report = tmp_path / "claims.db", tmp_path / "r.md"
    assert main(["import-claims", "--db", str(claims)]) == 0
    command = ["integrate", "--db", str(target), "--claims-db", str(claims), "--report", str(report)]
    assert main(command) == 0
    first = report.read_text(encoding="utf-8")
    assert main(command) == 0
    assert report.read_text(encoding="utf-8") == first
    assert "| **Total** | 155 | 53 | 102 | 30 | 67 |" in first
    imported = "SELECT DISTINCT m.slug, v.model_year, v.trim_name FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id WHERE v.id > 6"  # noqa: E501
    assert set(rows(target, imported)) == {
        ("honda-cr-v", 2016, "LX 2WD"),
        ("chevrolet-captiva", 2018, "LS 2.4N FWD MT"),
        ("chevrolet-captiva", 2018, "LT 2.4N AWD MT"),
        ("chevrolet-captiva", 2018, "LTZ 2.2D AWD AT"),
    }
    # Once a person verifies them, every value can be shown.
    connection = connect(target)
    with connection:
        connection.execute(
            "UPDATE technical_specification SET review_status = 'verified', reviewed_by = 'x',"
            " reviewed_at = '2000-01-01' WHERE availability = 'documented' AND vehicle_variant_id > 6"
        )
    for question in ("ficha del CRV", "ficha de la Captiva LTZ", "ficha de la Captiva"):
        found = retrieve(connection, question)
        assert found.of_kind("fact")
        assert screen_evidence(found)[1:] == ([], 0), question
    found = retrieve(connection, "potencia de la Captiva LTZ")
    raw = {"text": "La Captiva LTZ 2.2D AWD AT 2018 tiene una potencia de 184 CV."}
    raw["evidence_ids"] = [found.evidence[0].id]
    assert checks.check_reply(json.dumps({"statements": [raw]}), found) != ([], [])
    assert checks.check_reply(json.dumps({"statements": [raw]}), found)[1] == []
    connection.close()
