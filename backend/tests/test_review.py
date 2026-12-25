"""Review workflow, exercised through the API on throwaway databases."""

import shutil
import sqlite3
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import reviewers
from app.config import SPECS_DIR
from app.db.database import connect
from app.ingestion.__main__ import main as run_import
from app.ingestion.documents import TAOS_2023
from app.ingestion.extract import extract
from app.ingestion.store import save_document
from app.main import create_app


@pytest.fixture
def db_path(imported_db: Path, tmp_path: Path) -> Path:
    return Path(shutil.copy(imported_db, tmp_path / "test.db"))


def add_reviewer(db_path: Path, name: str = "Test Reviewer") -> dict[str, str]:
    connection = connect(db_path)
    try:
        return {"Authorization": f"Bearer {reviewers.issue_token(connection, name)}"}
    finally:
        connection.close()


@pytest.fixture
def auth(db_path: Path) -> dict[str, str]:
    return add_reviewer(db_path)


@pytest.fixture
def anonymous(db_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(db_path)) as client:
        yield client


@pytest.fixture
def client(anonymous: TestClient, auth: dict[str, str]) -> TestClient:
    anonymous.headers.update(auth)
    return anonymous


def queue(client: TestClient) -> dict:
    response = client.get("/api/v1/specifications")
    assert response.status_code == 200
    return response.json()


def claims(client: TestClient, key: str, trim: str = "Highline AT") -> list[dict]:
    body = queue(client)
    [variant] = [v["id"] for v in body["variants"] if v["trim"] == trim]
    return [
        s for s in body["specifications"] if s["variant_id"] == variant and s["spec_key"] == key
    ]


def send(client: TestClient, spec: dict, decision: str, **extra: object):
    return client.post(
        f"/api/v1/specifications/{spec['id']}/decisions",
        json={"decision": decision, "version": spec["version"], **extra},
    )


def reimport(db_path: Path) -> None:
    assert run_import(["--db", str(db_path), "--report", str(db_path.with_suffix(".md"))]) == 0


def rows(db_path: Path, sql: str) -> list[tuple]:
    connection = connect(db_path)
    try:
        return [tuple(row) for row in connection.execute(sql)]
    finally:
        connection.close()


# --- What the reviewer sees


def test_everything_starts_pending_with_its_evidence(anonymous: TestClient) -> None:
    body = queue(anonymous)
    assert len(body["variants"]) == 6
    assert len(body["specifications"]) == 84
    assert {s["review_status"] for s in body["specifications"]} == {"unreviewed"}
    for spec in body["specifications"]:
        assert spec["value"] and spec["original_text"] and spec["page_number"]
        assert spec["extraction_method"] in ("pdf_text", "image_transcription")
    assert all(source["url"].startswith("https://") for source in body["sources"])


def test_missing_fields_are_separate_and_carry_no_value(anonymous: TestClient) -> None:
    body = queue(anonymous)
    assert len(body["missing_fields"]) == 45
    documented = {(s["variant_id"], s["spec_key"]) for s in body["specifications"]}
    for field in body["missing_fields"]:
        assert (field["variant_id"], field["spec_key"]) not in documented
        assert field["explanation"]
        assert "value" not in field and "review_status" not in field


def test_only_the_taos_displacement_is_in_conflict(anonymous: TestClient) -> None:
    conflicting = [s for s in queue(anonymous)["specifications"] if s["conflicts"]]
    assert {s["spec_key"] for s in conflicting} == {"engine_displacement"}
    assert len(conflicting) == 6  # two claims for each of three trims
    table, label = claims(anonymous, "engine_displacement")
    assert (table["value"], table["page_number"], table["extraction_method"]) == (
        "1398 cm³", 2, "pdf_text",
    )  # fmt: skip
    assert (label["value"], label["page_number"], label["extraction_method"]) == (
        "1395 cm³", 3, "image_transcription",
    )  # fmt: skip
    assert table["conflicts"][0]["specification_id"] == label["id"]
    assert label["conflicts"][0]["specification_id"] == table["id"]


def test_source_file_is_served(anonymous: TestClient) -> None:
    source = queue(anonymous)["sources"][0]
    response = anonymous.get(f"/api/v1/sources/{source['id']}/file")
    assert response.headers["content-type"] == "application/pdf"
    assert response.content == (SPECS_DIR / source["file_name"]).read_bytes()
    assert anonymous.get("/api/v1/sources/999/file").status_code == 404


def test_replaced_source_file_is_not_served(
    anonymous: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = queue(anonymous)["sources"][0]
    (tmp_path / source["file_name"]).write_bytes(b"%PDF-other")
    monkeypatch.setattr("app.api.review.SPECS_DIR", tmp_path)
    assert anonymous.get(f"/api/v1/sources/{source['id']}/file").status_code == 409


# --- Decisions


@pytest.mark.parametrize("decision", ["verified", "rejected"])
def test_decision_records_who_when_and_why(client: TestClient, decision: str) -> None:
    [spec] = claims(client, "length")
    assert send(client, spec, decision, reason="  checked page 2  ").status_code == 204
    [after] = claims(client, "length")
    assert after["review_status"] == decision
    assert after["reviewed_by"] == "Test Reviewer"
    assert datetime.fromisoformat(after["reviewed_at"]).tzinfo is not None
    assert after["review_reason"] == "checked page 2"
    [entry] = after["history"]
    assert (entry["decision"], entry["reviewer"]) == (decision, "Test Reviewer")
    assert (entry["reason"], entry["value_seen"]) == ("checked page 2", "4468 mm")


def test_one_decision_changes_one_record(client: TestClient) -> None:
    [spec] = claims(client, "length")
    send(client, spec, "verified")
    everything = queue(client)["specifications"]
    assert [s["id"] for s in everything if s["review_status"] != "unreviewed"] == [spec["id"]]


def test_reason_is_optional(client: TestClient) -> None:
    [spec] = claims(client, "length")
    assert send(client, spec, "rejected", reason="   ").status_code == 204
    assert claims(client, "length")[0]["review_reason"] is None


def test_changing_a_decision_requires_reopening_and_keeps_history(client: TestClient) -> None:
    [spec] = claims(client, "length")
    assert send(client, spec, "reopened").status_code == 409
    send(client, spec, "verified")
    [spec] = claims(client, "length")
    assert send(client, spec, "rejected").status_code == 409
    assert send(client, spec, "reopened", reason="misread").status_code == 204
    [spec] = claims(client, "length")
    assert (spec["review_status"], spec["reviewed_by"], spec["reviewed_at"]) == (
        "unreviewed", None, None,
    )  # fmt: skip
    assert send(client, spec, "rejected").status_code == 204
    [spec] = claims(client, "length")
    assert [h["decision"] for h in spec["history"]] == ["verified", "reopened", "rejected"]


def test_conflicting_claims_cannot_both_be_verified(client: TestClient, db_path: Path) -> None:
    table, label = claims(client, "engine_displacement")
    assert send(client, label, "verified").status_code == 204
    refused = send(client, table, "verified")
    assert refused.status_code == 409
    assert "1395 cm³ (page 3) is already verified" in refused.json()["detail"]
    assert send(client, table, "rejected").status_code == 204
    # Settled: the rejected claim no longer counts as a contradiction.
    assert [c["conflicts"] for c in claims(client, "engine_displacement")] == [[], []]
    # The database refuses it too, whatever code is writing.
    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"):
        rows(
            db_path,
            "UPDATE technical_specification SET review_status = 'verified'"
            f" WHERE id = {table['id']}",
        )


def test_missing_fields_cannot_be_decided(client: TestClient, db_path: Path) -> None:
    [(missing_id,)] = rows(
        db_path,
        "SELECT min(id) FROM technical_specification WHERE availability = 'missing'",
    )
    response = send(client, {"id": missing_id, "version": "x"}, "verified")
    assert response.status_code == 409
    assert "missing from the source" in response.json()["detail"]


def test_stale_screen_is_refused(client: TestClient, db_path: Path) -> None:
    [spec] = claims(client, "length")
    connection = connect(db_path)
    with connection:
        connection.execute(
            "UPDATE technical_specification SET value_number = 1 WHERE id = ?", (spec["id"],)
        )
    connection.close()
    response = send(client, spec, "verified")
    assert response.status_code == 409
    assert "changed since" in response.json()["detail"]
    assert claims(client, "length")[0]["review_status"] == "unreviewed"


@pytest.mark.parametrize(
    "change",
    [
        {"decision": "approved"},
        {"decision": None},
        {"version": None},
        {"reason": "x" * 1001},
        {"reviewed_by": "Somebody Else"},
        {"value": "1"},
    ],
)
def test_invalid_requests_are_refused(client: TestClient, change: dict) -> None:
    [spec] = claims(client, "length")
    body = {"decision": "verified", "version": spec["version"], **change}
    response = client.post(f"/api/v1/specifications/{spec['id']}/decisions", json=body)
    assert response.status_code == 422
    assert claims(client, "length")[0]["review_status"] == "unreviewed"


def test_unknown_specification(client: TestClient) -> None:
    assert send(client, {"id": 99999, "version": "x"}, "verified").status_code == 404


# --- Permissions


@pytest.mark.parametrize("header", [None, "Bearer wrong", "Bearer ", "Basic abc"])
def test_deciding_requires_a_reviewer_token(
    anonymous: TestClient, auth: dict[str, str], db_path: Path, header: str | None
) -> None:
    if header is not None:
        anonymous.headers["Authorization"] = header
    [spec] = claims(anonymous, "length")  # reading stays open
    assert send(anonymous, spec, "verified").status_code == 401
    assert anonymous.get("/api/v1/reviewer").status_code == 401
    assert claims(anonymous, "length")[0]["review_status"] == "unreviewed"
    assert rows(db_path, "SELECT * FROM specification_decision") == []


def test_decisions_are_attributed_to_the_token_holder(client: TestClient, db_path: Path) -> None:
    assert client.get("/api/v1/reviewer").json() == {"name": "Test Reviewer"}
    client.headers.update(add_reviewer(db_path, "Second Reviewer"))
    [spec] = claims(client, "length")
    send(client, spec, "verified")
    assert claims(client, "length")[0]["reviewed_by"] == "Second Reviewer"


def test_new_token_replaces_the_old_one_and_is_stored_hashed(
    client: TestClient, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert reviewers.main([" Test   Reviewer ", "--db", str(db_path)]) == 0
    token = capsys.readouterr().out.split()[-1]
    assert client.get("/api/v1/reviewer").status_code == 401
    client.headers["Authorization"] = f"Bearer {token}"
    assert client.get("/api/v1/reviewer").status_code == 200
    [(name, stored)] = rows(db_path, "SELECT name, token_sha256 FROM reviewer")
    assert name == "Test Reviewer" and token not in stored


# --- Persistence and repeated imports


def test_decisions_survive_restart_and_repeated_imports(client: TestClient, db_path: Path) -> None:
    table, label = claims(client, "engine_displacement")
    [length] = claims(client, "length")
    send(client, label, "verified", reason="label")
    send(client, table, "rejected")
    send(client, length, "verified")
    before = queue(client)
    reimport(db_path)
    reimport(db_path)
    with TestClient(create_app(db_path)) as restarted:
        assert queue(restarted) == before


def test_changed_extraction_does_not_touch_reviewed_records(
    client: TestClient, db_path: Path
) -> None:
    """A later profile fix may alter pending claims only."""
    [length] = claims(client, "length")
    send(client, length, "verified")
    [length] = claims(client, "length")

    document = extract(SPECS_DIR / TAOS_2023.file_name, TAOS_2023)
    variants = []
    for variant in document.variants:
        specs = tuple(
            # The new extraction loses 'length' and 'width' and finds 'seats' on page 1.
            replace(s, value=None, method=None, page=None, locator=None, excerpt=None, note="gone")
            if s.key in ("length", "width")
            else replace(
                next(x for x in variant.specs if x.key == "engine_cylinders"), key="seats", page=1
            )
            if s.key == "seats"
            else s
            for s in variant.specs
        )
        variants.append(replace(variant, specs=specs))
    connection = connect(db_path)
    with connection:
        save_document(
            connection,
            replace(document, variants=tuple(variants)),
            source_url=None,
            captured_at="2000-01-01",
            extracted_at="2000-01-01",
        )
    connection.close()

    assert claims(client, "length") == [length]
    assert claims(client, "width") == []
    assert len(claims(client, "seats")) == 1
    missing = {(m["variant_id"], m["spec_key"]) for m in queue(client)["missing_fields"]}
    assert (length["variant_id"], "width") in missing
    assert (length["variant_id"], "length") not in missing
    assert (length["variant_id"], "seats") not in missing
    assert {s["url"] is None for s in queue(client)["sources"]} == {False}
