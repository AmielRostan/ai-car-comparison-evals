"""Source mappings and batches of verifications, exercised through the API.

The sheets are made up, so that the tests run without the research PDFs. The last test uses the
real ones when they are present.
"""

import json
import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_integration import read as read_with_notes

from app import reviewers
from app.chat.retrieval import retrieve
from app.config import SPECS_DIR
from app.db.database import connect, connect_read_only, init_db
from app.ingestion.documents import SPEC_KEYS
from app.ingestion.extract import ExtractedDocument
from app.main import create_app
from app.repositories.mappings import MappingFiles
from app.research import documents as docs
from app.research.__main__ import main
from app.research.claims import save_claims
from app.research.documents import DOCUMENTS, ResearchDocument
from app.research.integrate import apply_plan, build_plan
from app.research.manifest import load_manifest
from app.research.mappings import MappingProposal, load_proposals

KUGA, TERRITORY = docs.KUGA, docs.TERRITORY  # neither prints its year
FAKE = (KUGA, TERRITORY)
PAGE = "https://example.com/launch"


def read(path: Path, document: ResearchDocument) -> ExtractedDocument:
    """Two values per trim: the power has no note, the gearbox has one."""
    found = read_with_notes(path, document)
    return replace(
        found,
        variants=tuple(
            replace(
                v,
                specs=tuple(
                    replace(s, note=None) if s.key == "horsepower" else s for s in v.specs
                ),
            )
            for v in found.variants
        ),
    )


def proposal(name: str, source: str, trim: str, year: int, *, stated: bool = True) -> MappingProposal:
    evidence = {"url": PAGE, "title": "Launch", "publisher": "Press", "market": "AR",
                "published": "2016-12-20", "access": "read", "stance": "context"}  # fmt: skip
    if stated:
        evidence |= {"stance": "supports", "quote": f"Ford Kuga modelo {year}"}
    return MappingProposal(
        id=name, source_id=source, trim=trim, model_year=year, confidence="low",
        rationale="Because.", uncertainties=("Something.",), evidence=(evidence,),
    )  # fmt: skip


PROPOSALS = (
    proposal("sel", "kuga-sheet-2016", "SEL", 2017),
    proposal("titanium-2017", "kuga-sheet-2016", "TITANIUM", 2017, stated=False),
    proposal("titanium-2018", "kuga-sheet-2016", "TITANIUM", 2018),
    proposal("territory", "territory-sheet-2020", "TITANIUM", 2020),
)


class Desk:
    """The review of one throwaway pair of databases."""

    def __init__(self, folder: Path, main_db: Path) -> None:
        self.db = Path(shutil.copy(main_db, folder / "main.db"))
        self.claims = folder / "research_claims.db"
        self.files = MappingFiles(load_manifest(), PROPOSALS, folder / "specs", FAKE, read)
        init_db(self.claims)
        connection = connect(self.claims)
        sources = {s.id: s for m in self.files.manifest.models for s in m.sources}
        with connection:
            for document in FAKE:
                path = self.files.specs_dir / document.file_name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
                save_claims(
                    connection, read(path, document), sources[document.source_id],
                    captured_at="2026-12-25", extracted_at="2026-12-25T10:00:00+00:00",
                )  # fmt: skip
        connection.close()
        self.app = create_app(self.db)
        self.app.state.mappings = self.files
        self.client = TestClient(self.app)
        connection = connect(self.db)
        token = reviewers.issue_token(connection, "Reviewer")
        connection.close()
        self.client.headers["Authorization"] = f"Bearer {token}"

    def overview(self) -> dict:
        response = self.client.get("/api/v1/mappings")
        assert response.status_code == 200
        return response.json()

    def mapping(self, name: str) -> dict:
        return next(m for m in self.overview()["mappings"] if m["id"] == name)

    def decide(self, name: str, decision: str, **extra: object):
        sent = {"decision": decision, "version": self.mapping(name)["version"], **extra}
        return self.client.post(f"/api/v1/mappings/{name}/decisions", json=sent)

    def approve(self, name: str) -> dict:
        response = self.decide(name, "approved")
        assert response.status_code == 200, response.text
        return response.json()

    def queue(self) -> dict:
        return self.client.get("/api/v1/specifications").json()

    def specs(self, trim: str, key: str | None = None) -> list[dict]:
        body = self.queue()
        ids = [v["id"] for v in body["variants"] if v["trim"] == trim]
        return [s for s in body["specifications"]
                if s["variant_id"] in ids and key in (None, s["spec_key"])]  # fmt: skip

    def review(self, spec: dict, decision: str):
        sent = {"decision": decision, "version": spec["version"]}
        return self.client.post(f"/api/v1/specifications/{spec['id']}/decisions", json=sent)

    def batch(self, specs: list[dict], key: str = "0123456789abcdef", **extra: object):
        sent = {"key": key, "variant_id": specs[0]["variant_id"],
                "claims": [{"id": s["id"], "version": s["version"]} for s in specs], **extra}  # fmt: skip
        return self.client.post("/api/v1/review-batches", json=sent)

    def rows(self, sql: str) -> list[tuple]:
        connection = connect_read_only(self.db)
        try:
            return [tuple(row) for row in connection.execute(sql)]
        finally:
            connection.close()

    def execute(self, sql: str) -> None:
        connection = connect(self.db)
        with connection:
            connection.execute(sql)
        connection.close()

    def evidence(self) -> list[list[tuple]]:
        tables = ("technical_specification", "vehicle_variant", "evidence_source")
        return [self.rows(f"SELECT * FROM {table} ORDER BY id") for table in tables]

    def integrate(self) -> dict[str, int]:
        claims, connection = connect_read_only(self.claims), connect(self.db)
        try:
            with connection:
                plan = build_plan(claims, connection, self.files.manifest, self.files.specs_dir,
                                  documents=FAKE, read=read)  # fmt: skip
                return dict(apply_plan(connection, plan))
        finally:
            claims.close()
            connection.close()


@pytest.fixture
def desk(reviewed_db: Path, tmp_path: Path) -> Iterator[Desk]:
    bench = Desk(tmp_path, reviewed_db)
    with bench.client:
        yield bench


# --- The proposals


def test_the_project_proposals_are_valid_and_claim_no_more_than_was_read() -> None:
    proposals = load_proposals()
    documents = {d.source_id: d for d in DOCUMENTS}
    covered = {(p.source_id, p.trim) for p in proposals}
    assert covered == {
        (d.source_id, trim) for d in documents.values() if not d.year_printed for trim in d.trims
    }
    for item in proposals:
        assert item.confidence != "high"  # no manufacturer document states any of these years
        assert item.needs_evidence == (item.id not in {
            "accord-exl-v6-2017", "crv-ext-awd-2018", "kuga-titanium-2018",
        })  # fmt: skip


@pytest.mark.parametrize(
    "change",
    [
        {"quote": "Publicado en 2016"},  # another year
        {"quote": "Kuga 20170 km"},  # digits, not a year
        {"quote": None},
        {"access": "refused"},
        {"stance": "context"},
        {"stance": "contradicts"},
        {"market": "US"},
    ],
)
def test_evidence_must_state_the_year_in_words_that_were_read(change: dict) -> None:
    good = proposal("x", "kuga-sheet-2016", "SEL", 2017).model_dump(mode="json")
    MappingProposal.model_validate(good)
    good["evidence"][0] |= change
    with pytest.raises(ValidationError):
        MappingProposal.model_validate(good)


def test_a_date_of_publication_never_makes_a_year_certain() -> None:
    weak = proposal("x", "kuga-sheet-2016", "SEL", 2016, stated=False)
    assert weak.evidence[0].published.year == 2016 and weak.needs_evidence
    with pytest.raises(ValidationError, match="confidence is low"):
        MappingProposal.model_validate(weak.model_dump(mode="json") | {"confidence": "medium"})


# --- Approving


def test_overview_shows_the_claims_and_counts(desk: Desk) -> None:
    body = desk.overview()
    counts = {c["slug"]: c for c in body["counts"]}
    assert len(counts) == 11
    assert counts["ford-kuga"] == {
        "slug": "ford-kuga", "model": "Ford Kuga", "imported": 0, "pending": 0, "verified": 0,
        "rejected": 0, "quarantined": 6,
    }  # fmt: skip
    assert counts["volkswagen-taos"]["pending"] == 6  # the contradictory displacement
    assert len(body["quarantined"]) == 10
    sel = desk.mapping("sel")
    assert (sel["status"], sel["needs_evidence"]) == ("pending", False)
    assert [(c["label"], c["value"], c["page_number"]) for c in sel["claims"]] == [
        ("Power", "240 CV", 1), ("Transmission", "automatic", 1),
    ]  # fmt: skip
    assert desk.mapping("titanium-2017")["needs_evidence"]


def test_approving_imports_one_column_as_pending(desk: Desk) -> None:
    before = desk.evidence()
    result = desk.approve("sel")
    assert result["changed"] and result["effect"] == "2 claims imported as pending"
    added = desk.rows(
        "SELECT m.slug, v.model_year, v.trim_name, s.review_status, s.reviewed_by, count(*)"
        " FROM technical_specification s JOIN vehicle_variant v ON v.id = s.vehicle_variant_id"
        " JOIN vehicle_model m ON m.id = v.vehicle_model_id WHERE v.id > 6 GROUP BY 1, 2, 3, 4, 5"
    )
    assert added == [("ford-kuga", 2017, "SEL", "unreviewed", None, len(SPEC_KEYS))]
    after = desk.evidence()
    assert all(new[: len(old)] == old for old, new in zip(before, after, strict=True))
    assert desk.rows("SELECT * FROM specification_decision") == []
    mapping = desk.mapping("sel")
    assert (mapping["status"], mapping["dependents"]["pending"]) == ("approved", 2)
    assert mapping["history"][0]["reviewer"] == "Reviewer"
    assert next(c for c in desk.overview()["counts"] if c["slug"] == "ford-kuga")["quarantined"] == 4


def test_the_assistant_ignores_a_mapping_until_a_value_is_verified(desk: Desk) -> None:
    question = "potencia del Kuga SEL"
    desk.approve("sel")
    connection = connect_read_only(desk.db)
    assert retrieve(connection, question).evidence == ()
    desk.batch(desk.specs("SEL", "horsepower"))
    found = retrieve(connection, question)
    connection.close()
    assert [(e.kind, e.claims[0].value) for e in found.evidence] == [("fact", "240 CV")]


def test_the_approved_year_replaces_the_assumed_one(desk: Desk) -> None:
    desk.approve("titanium-2018")
    years = "SELECT model_year FROM vehicle_variant WHERE trim_name = 'TITANIUM'"
    assert desk.rows(years) == [(2018,)]
    [(notes,)] = desk.rows(
        f"SELECT notes FROM evidence_source WHERE file_name = '{KUGA.file_name}'"
    )
    assert "A person approved the year" in notes and "2017 is an assumption" not in notes


def test_a_year_nobody_stated_needs_evidence_from_the_reviewer(desk: Desk) -> None:
    before = desk.evidence()
    for extra in (
        {},
        {"evidence_url": PAGE},
        {"evidence_url": PAGE, "evidence_quote": "publicado hace poco"},
        {"evidence_url": PAGE, "evidence_quote": "Kuga 2018"},
    ):
        assert desk.decide("titanium-2017", "approved", **extra).status_code == 409, extra
    bad_link = {"evidence_url": "javascript:alert(1)", "evidence_quote": "Kuga 2017"}
    assert desk.decide("titanium-2017", "approved", **bad_link).status_code == 422
    assert desk.evidence() == before and desk.rows("SELECT * FROM mapping_decision") == []
    good = {"evidence_url": PAGE, "evidence_quote": "Kuga modelo 2017"}
    assert desk.decide("titanium-2017", "approved", **good).status_code == 200
    [entry] = desk.mapping("titanium-2017")["history"]
    assert entry["reviewer_evidence"] == {"url": PAGE, "quote": "Kuga modelo 2017"}


def test_one_column_has_one_year_at_a_time(desk: Desk) -> None:
    desk.approve("titanium-2018")
    good = {"evidence_url": PAGE, "evidence_quote": "Kuga modelo 2017"}
    refused = desk.decide("titanium-2017", "approved", **good)
    assert refused.status_code == 409 and "already mapped to 2018" in refused.json()["detail"]
    assert desk.decide("titanium-2018", "reversed", reason="wrong year").status_code == 200
    assert desk.decide("titanium-2017", "approved", **good).status_code == 200
    years = "SELECT model_year FROM vehicle_variant WHERE trim_name = 'TITANIUM'"
    assert desk.rows(years) == [(2017,)]


def test_the_same_trim_of_two_models_stays_apart(desk: Desk) -> None:
    desk.approve("titanium-2018")
    desk.approve("territory")
    found = desk.rows(
        "SELECT m.slug, v.model_year, s.value_number, e.content_sha256"
        " FROM technical_specification s JOIN vehicle_variant v ON v.id = s.vehicle_variant_id"
        " JOIN vehicle_model m ON m.id = v.vehicle_model_id"
        " JOIN evidence_source e ON e.id = s.evidence_source_id"
        " WHERE v.trim_name = 'TITANIUM' AND s.spec_key = 'horsepower' ORDER BY 1"
    )
    assert found == [
        ("ford-kuga", 2018, 242, KUGA.sha256), ("ford-territory", 2020, 144, TERRITORY.sha256),
    ]  # fmt: skip


def test_repeating_a_decision_changes_nothing(desk: Desk) -> None:
    version = desk.mapping("sel")["version"]
    desk.approve("sel")
    before, log = desk.evidence(), desk.rows("SELECT * FROM mapping_decision")
    sent = {"decision": "approved", "version": version}  # the same request, sent twice
    again = desk.client.post("/api/v1/mappings/sel/decisions", json=sent)
    assert (again.status_code, again.json()["changed"]) == (200, False)
    assert desk.integrate() == {"unchanged": len(SPEC_KEYS)}
    assert desk.evidence() == before and desk.rows("SELECT * FROM mapping_decision") == log


def test_a_rejected_mapping_keeps_its_claims_out(desk: Desk) -> None:
    before = desk.evidence()
    assert desk.decide("sel", "rejected", reason="no").json()["status"] == "rejected"
    assert desk.integrate() == {} and desk.evidence() == before
    assert "already rejected" in desk.decide("sel", "approved").json()["detail"]
    assert desk.decide("sel", "reversed", reason="new evidence").status_code == 200
    desk.approve("sel")
    decisions = [h["decision"] for h in desk.mapping("sel")["history"]]
    assert decisions == ["rejected", "reversed", "approved"]


def test_stale_unknown_and_anonymous_requests_are_refused(desk: Desk) -> None:
    stale = {"decision": "approved", "version": "0" * 16}
    url = "/api/v1/mappings/sel/decisions"
    assert desk.client.post(url, json=stale).status_code == 409
    assert desk.client.post(url.replace("sel", "none"), json=stale).status_code == 404
    assert desk.decide("sel", "verified").status_code == 422
    del desk.client.headers["Authorization"]
    assert desk.decide("sel", "approved").status_code == 401
    assert desk.batch([{"id": 1, "version": "x", "variant_id": 1}]).status_code == 401
    assert desk.rows("SELECT * FROM mapping_decision") == []


def test_an_approval_that_cannot_import_is_not_recorded(desk: Desk) -> None:
    twin = (
        "INSERT INTO vehicle_variant (vehicle_model_id, generation, model_year, engine,"
        " transmission, trim_name) SELECT id, 'second', 2017, 'EcoBoost', 'AT', 'sel'"
        " FROM vehicle_model WHERE slug = 'ford-kuga'"
    )
    desk.execute(twin)
    before = desk.evidence()
    refused = desk.decide("sel", "approved")
    assert refused.status_code == 409 and "EcoBoost" in refused.json()["detail"]
    (desk.files.specs_dir / TERRITORY.file_name).unlink()
    assert "no local copy" in desk.decide("territory", "approved").json()["detail"]
    desk.claims.unlink()
    assert not desk.overview()["claims_available"]
    assert desk.decide("titanium-2018", "approved").status_code == 409
    assert desk.evidence() == before and desk.rows("SELECT * FROM mapping_decision") == []


def test_an_unclear_value_stays_quarantined_after_approval(desk: Desk) -> None:
    unclear = replace(KUGA, unclear={"horsepower": "nobody knows how it was measured"})
    desk.app.state.mappings = replace(desk.files, documents=(unclear, TERRITORY))
    result = desk.approve("sel")
    assert "1 claims imported" in result["effect"] and "nobody knows" in result["effect"]
    assert desk.specs("SEL", "horsepower") == []
    held = [c for c in desk.overview()["quarantined"] if c["variant"] == "2017 SEL"]
    assert [(c["label"], c["reason"]) for c in held] == [
        ("Power", "nobody knows how it was measured")
    ]


# --- Reversing


def test_reversing_restores_the_database_and_can_be_repeated(desk: Desk) -> None:
    before = desk.evidence()
    desk.approve("sel")
    assert desk.decide("sel", "reversed").status_code == 409  # a reason is required
    result = desk.decide("sel", "reversed", reason="wrong sheet").json()
    assert result["effect"] == "2 pending claims returned to quarantine"
    assert desk.evidence() == before
    assert desk.integrate() == {} and desk.evidence() == before
    assert desk.decide("sel", "reversed", reason="again").json()["changed"] is False
    [effect] = desk.rows("SELECT effect FROM mapping_decision WHERE decision = 'reversed'")
    assert json.loads(effect[0])["returned"] == ["Power: 240 CV", "Transmission: automatic"]
    desk.approve("sel")
    assert len(desk.specs("SEL")) == 2


def test_reversing_leaves_the_other_columns_of_the_sheet(desk: Desk) -> None:
    desk.approve("sel")
    desk.approve("titanium-2018")
    kept = desk.specs("TITANIUM")
    desk.decide("sel", "reversed", reason="wrong")
    assert desk.specs("TITANIUM") == kept and desk.specs("SEL") == []


def test_reversing_never_undoes_a_decision_on_a_value(desk: Desk) -> None:
    desk.approve("sel")
    [power], [gearbox] = desk.specs("SEL", "horsepower"), desk.specs("SEL", "transmission")
    desk.review(power, "verified")
    before = desk.evidence()
    refused = desk.decide("sel", "reversed", reason="wrong")
    assert refused.status_code == 409 and "Power: 240 CV" in refused.json()["detail"]
    assert desk.evidence() == before and desk.mapping("sel")["status"] == "approved"

    [power] = desk.specs("SEL", "horsepower")
    desk.review(power, "reopened")
    result = desk.decide("sel", "reversed", reason="wrong").json()
    assert "1 reopened claims kept and marked rejected" in result["effect"]
    [left] = desk.specs("SEL")  # the gearbox, never decided, went back to quarantine
    assert (left["id"], left["review_status"]) == (power["id"], "rejected")
    assert left["review_reason"] == "Mapping reversed: wrong"
    assert [h["decision"] for h in left["history"]] == ["verified", "reopened", "rejected"]
    assert gearbox["id"] != left["id"]


def test_reversing_keeps_a_rejected_value_as_it_is(desk: Desk) -> None:
    desk.approve("sel")
    desk.review(desk.specs("SEL", "horsepower")[0], "rejected")
    [rejected] = desk.specs("SEL", "horsepower")
    desk.decide("sel", "reversed", reason="wrong")
    assert desk.specs("SEL") == [rejected]


def test_reversing_is_refused_while_an_advert_is_linked(desk: Desk) -> None:
    desk.approve("sel")
    desk.execute(
        "INSERT INTO evidence_source (id, source_type, url, market_code, captured_at)"
        " VALUES (900, 'marketplace_listing', 'https://example.com/ad', 'AR', '2026-01-01')"
    )
    desk.execute(
        "INSERT INTO market_listing (vehicle_model_id, vehicle_variant_id, variant_match_status,"
        " evidence_source_id, advertised_title, asking_price, currency, observed_at)"
        " SELECT vehicle_model_id, id, 'exact', 900, 'Kuga', 1, 'USD', '2026-01-01'"
        " FROM vehicle_variant WHERE trim_name = 'SEL'"
    )
    assert "market_listing" in desk.decide("sel", "reversed", reason="x").json()["detail"]
    assert len(desk.specs("SEL")) == 2


def test_an_old_screen_cannot_verify_a_reused_id(desk: Desk) -> None:
    """The ids of removed claims are used again, here by the same sheet under another year."""
    good = {"evidence_url": PAGE, "evidence_quote": "Kuga modelo 2017"}
    desk.decide("titanium-2017", "approved", **good)
    [old] = desk.specs("TITANIUM", "horsepower")
    desk.decide("titanium-2017", "reversed", reason="wrong year")
    desk.approve("titanium-2018")
    [new] = desk.specs("TITANIUM", "horsepower")
    assert old["id"] == new["id"] and old["value"] == new["value"]
    assert desk.review(old, "verified").status_code == 409
    assert desk.batch([old]).status_code == 409
    assert desk.batch([new]).status_code == 200


# --- Verifying several values at once


def plain(desk: Desk, trim: str = "Highline AT") -> list[dict]:
    """Pending values of a Taos that a batch may include."""
    desk.execute(
        "UPDATE technical_specification SET review_status = 'unreviewed', reviewed_by = NULL,"
        " reviewed_at = NULL WHERE vehicle_variant_id = 5"
    )
    return [s for s in desk.specs(trim) if not s["individual_reasons"]]


def test_a_batch_verifies_only_what_was_selected_and_logs_each(desk: Desk) -> None:
    chosen = plain(desk)[:3]
    others = [s for s in desk.queue()["specifications"] if s["id"] not in {c["id"] for c in chosen}]
    response = desk.batch(chosen, reason="page 2 checked")
    assert response.json() == {"verified": 3, "repeated": False}
    after = {s["id"]: s for s in desk.queue()["specifications"]}
    for claim in chosen:
        [entry] = after[claim["id"]]["history"]
        assert after[claim["id"]]["review_status"] == "verified"
        assert (entry["reviewer"], entry["value_seen"], entry["reason"]) == (
            "Reviewer", claim["value"], "page 2 checked",
        )  # fmt: skip
    assert [after[s["id"]] for s in others] == others
    assert desk.rows("SELECT count(*) FROM review_batch_item") == [(3,)]


def test_repeating_a_batch_changes_nothing(desk: Desk) -> None:
    chosen = plain(desk)[:2]
    desk.batch(chosen)
    before = desk.evidence()
    assert desk.batch(chosen).json() == {"verified": 2, "repeated": True}
    assert desk.batch(chosen[:1]).status_code == 409  # the key belongs to another selection
    assert desk.batch(chosen, key="another-key-12345").status_code == 409
    assert desk.evidence() == before
    assert desk.rows("SELECT count(*) FROM specification_decision") == [(2,)]


def test_one_bad_claim_stops_the_whole_batch(desk: Desk) -> None:
    good = plain(desk)[:2]
    every = desk.specs("Highline AT")
    bad = {
        "stale": [good[0] | {"version": "0" * 16}],
        "conflict": [s for s in every if s["conflicts"]][:1],
        "note": [s for s in every if s["extraction_note"]][:1],
        "picture": [s for s in every if s["extraction_method"] != "pdf_text"][:1],
        "other variant": desk.specs("Comfortline AT", "length"),
        "twice": good[:1],
        "missing": [{"id": desk.rows(
            "SELECT id FROM technical_specification WHERE availability = 'missing'"
            " AND vehicle_variant_id = 5")[0][0], "version": "x"}],
    }  # fmt: skip
    before = desk.evidence()
    for name, [claim] in bad.items():
        chosen = good[1:] + [claim] if name == "stale" else good + [claim]
        assert desk.batch(chosen).status_code == 409, name
    unknown = {"id": 99999, "version": "x"}
    assert desk.batch([*good, unknown]).status_code == 404
    assert desk.batch(good, everything=True).status_code == 422
    empty = {"key": "0123456789abcdef", "variant_id": 5, "claims": []}
    assert desk.client.post("/api/v1/review-batches", json=empty).status_code == 422
    assert desk.evidence() == before
    assert desk.rows("SELECT * FROM specification_decision") == []
    assert desk.rows("SELECT * FROM review_batch") == []


def test_doubtful_claims_say_why_they_need_their_own_decision(desk: Desk) -> None:
    [spec] = [s for s in plain(desk) if s["spec_key"] == "length"]
    desk.review(spec, "verified")
    [spec] = desk.specs("Highline AT", "length")
    desk.review(spec, "reopened")
    [spec] = desk.specs("Highline AT", "length")
    assert spec["individual_reasons"] == ["It was decided before and reopened."]
    assert desk.batch([spec]).status_code == 409
    assert desk.review(spec, "verified").status_code == 204  # on its own it can be decided
    for claim in desk.specs("Highline AT", "engine_displacement"):
        assert claim["individual_reasons"][0] == "Another claim gives a different value."


# --- Files and upgrades


def test_the_sheet_can_be_opened_before_it_is_imported(desk: Desk) -> None:
    assert desk.client.get("/api/v1/mappings/sel/file").status_code == 409  # not the real file
    assert desk.client.get("/api/v1/mappings/none/file").status_code == 404


def test_upgrading_keeps_every_record(desk: Desk) -> None:
    desk.review(plain(desk)[0], "verified")
    for table in ("review_batch_item", "review_batch", "mapping_decision"):
        desk.execute(f"DROP TABLE {table}")
    connection = sqlite3.connect(desk.db)
    connection.execute("ALTER TABLE technical_specification DROP COLUMN measurement_condition")
    connection.execute("PRAGMA user_version = 3")
    connection.close()
    specs, *others = desk.evidence()
    before = [[(*row, None) for row in specs], *others], desk.rows("SELECT * FROM specification_decision")
    init_db(desk.db)
    assert (desk.evidence(), desk.rows("SELECT * FROM specification_decision")) == before
    desk.approve("sel")


@pytest.mark.skipif(
    not all((SPECS_DIR / d.file_name).is_file() for d in DOCUMENTS),
    reason="the research PDFs are local only; see docs/market-research.md",
)
def test_real_sheets(reviewed_db: Path, tmp_path: Path) -> None:
    target = Path(shutil.copy(reviewed_db, tmp_path / "main.db"))
    claims, report = tmp_path / "research_claims.db", tmp_path / "r.md"
    command = ["integrate", "--db", str(target), "--claims-db", str(claims), "--report", str(report)]
    assert main(["import-claims", "--db", str(claims)]) == 0
    assert main(command) == 0
    connection = connect(target)
    headers = {"Authorization": f"Bearer {reviewers.issue_token(connection, 'Reviewer')}"}
    connection.close()
    with TestClient(create_app(target), headers=headers) as client:

        def overview() -> dict:
            return client.get("/api/v1/mappings").json()

        def quarantined() -> int:
            return sum(c["quarantined"] for c in overview()["counts"])

        assert quarantined() == 102
        ready = {m["id"]: m["version"] for m in overview()["mappings"] if not m["needs_evidence"]}
        for name, version in ready.items():
            sent = {"decision": "approved", "version": version}
            assert client.post(f"/api/v1/mappings/{name}/decisions", json=sent).status_code == 200
            assert client.get(f"/api/v1/mappings/{name}/file").status_code == 200
        assert quarantined() == 102 - 12 - 13 - 13
        queue = client.get("/api/v1/specifications").json()
        years = {(v["model"], v["model_year"], v["trim"]) for v in queue["variants"]}
        assert {("Honda Accord", 2017, "EXL V6"), ("Honda CR-V", 2018, "EXT AWD"),
                ("Ford Kuga", 2018, "TITANIUM")} <= years  # fmt: skip
        assert not any(model == "Ford Kuga" and year != 2018 for model, year, _ in years)
    assert main(command) == 0  # the command agrees with what the review did
    assert "| **Total** | 155 | 91 | 64 |" in report.read_text(encoding="utf-8")
