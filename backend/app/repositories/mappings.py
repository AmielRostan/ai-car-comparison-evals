"""Human decisions on source mappings, and what they do to the claims.

Approving a mapping copies the claims of one column to the main database as unreviewed. Reversing
it takes back the ones nobody ever decided on. A decision on a value is never undone here.
"""

import hashlib
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

from app.config import SPECS_DIR
from app.db.database import connect_read_only
from app.ingestion.documents import SPEC_KEYS
from app.ingestion.extract import ExtractionError
from app.ingestion.report import format_value
from app.repositories.review import CLAIMS, now, record
from app.research.claims import extract_document
from app.research.documents import DOCUMENTS, ResearchDocument
from app.research.integrate import (
    NO_PRINTED_YEAR,
    Plan,
    Reader,
    apply_plan,
    approved_mappings,
    build_plan,
)
from app.research.manifest import Manifest, Source, load_manifest
from app.research.mappings import MappingProposal, load_proposals, states_year
from app.reviewers import Reviewer
from app.schemas.mapping import (
    Dependents,
    Mapping,
    MappingClaim,
    MappingDecision,
    MappingOverview,
    MappingRequest,
    MappingResult,
    MappingSource,
    ModelCounts,
    QuarantinedClaim,
)

NOT_IMPORTED = "it was not imported yet: run `python -m app.research integrate`"


class MappingNotFound(Exception):
    pass


class MappingRefused(Exception):
    """The decision does not fit the current state of the evidence."""


@dataclass(frozen=True)
class MappingFiles:
    """Where the proposals and the claims behind them come from."""

    manifest: Manifest
    proposals: tuple[MappingProposal, ...]
    specs_dir: Path = SPECS_DIR
    documents: tuple[ResearchDocument, ...] = DOCUMENTS
    read: Reader = extract_document

    def document(self, proposal: MappingProposal) -> ResearchDocument:
        return next(d for d in self.documents if d.source_id == proposal.source_id)

    def source(self, proposal: MappingProposal) -> Source:
        return next(
            s for m in self.manifest.models for s in m.sources if s.id == proposal.source_id
        )


@cache
def project_files() -> MappingFiles:
    return MappingFiles(load_manifest(), load_proposals())


ResearchRows = dict[tuple[str, str], list[sqlite3.Row]]  # by document hash and trim


def _research_rows(claims_db: Path) -> ResearchRows:
    rows: ResearchRows = defaultdict(list)
    if claims_db.is_file():
        connection = connect_read_only(claims_db)
        try:
            for row in connection.execute(
                f"{CLAIMS} WHERE s.availability = 'documented' ORDER BY s.id"
            ):
                rows[row["content_sha256"], row["trim_name"]].append(row)
        finally:
            connection.close()
    order = {key: position for position, key in enumerate(SPEC_KEYS)}
    for own in rows.values():
        own.sort(key=lambda row: order.get(row["spec_key"], len(order)))
    return rows


def _history(
    connection: sqlite3.Connection, sha256: str, trim: str, year: int
) -> list[sqlite3.Row]:
    return connection.execute(
        """
        SELECT d.*, r.name AS reviewer FROM mapping_decision d
        JOIN reviewer r ON r.id = d.reviewer_id
        WHERE d.content_sha256 = ? AND d.trim_name = ? AND d.model_year = ? ORDER BY d.id
        """,
        (sha256, trim, year),
    ).fetchall()


def _dependents(
    connection: sqlite3.Connection, sha256: str, trim: str, year: int
) -> list[sqlite3.Row]:
    """Everything in the main database that this column gave for this year, gaps included."""
    return connection.execute(
        f"{CLAIMS} WHERE e.content_sha256 = ? AND v.trim_name = ? AND v.model_year = ?"
        " ORDER BY s.id",
        (sha256, trim, year),
    ).fetchall()


def _label(row: sqlite3.Row) -> str:
    return f"{SPEC_KEYS.get(row['spec_key'], row['spec_key'])}: {format_value(row)}"


def _describe(effect: dict) -> str:
    """The stored effect of a decision in words."""
    parts = []
    if "imported" in effect:
        parts.append(f"{effect['imported']} claims imported as pending")
        if effect["held"]:
            parts.append(f"{len(effect['held'])} still quarantined ({'; '.join(effect['held'])})")
        if effect["kept"]:
            parts.append(f"{effect['kept']} already there and left as they were")
    if "returned" in effect:
        parts.append(f"{len(effect['returned'])} pending claims returned to quarantine")
        if effect["marked_rejected"]:
            parts.append(
                f"{len(effect['marked_rejected'])} reopened claims kept and marked rejected"
            )
        if effect["kept_rejected"]:
            parts.append(f"{effect['kept_rejected']} rejected claims left as they were")
    return ", ".join(parts) or "no claims changed"


def _mapping(
    connection: sqlite3.Connection,
    files: MappingFiles,
    proposal: MappingProposal,
    research: ResearchRows,
) -> Mapping:
    document, source = files.document(proposal), files.source(proposal)
    rows = research.get((document.sha256, proposal.trim), [])
    column = (document.sha256, proposal.trim, proposal.model_year)
    history = _history(connection, *column)
    dependents = [d for d in _dependents(connection, *column) if d["availability"] != "missing"]
    latest = history[-1]["decision"] if history else "reversed"
    model = connection.execute(
        "SELECT make || ' ' || name FROM vehicle_model WHERE slug = ?", (document.model_slug,)
    ).fetchone()[0]
    mapping = Mapping(
        id=proposal.id,
        version="",
        status="pending" if latest == "reversed" else latest,
        model_slug=document.model_slug,
        model=model,
        model_year=proposal.model_year,
        trim=proposal.trim,
        engine=rows[0]["engine"] if rows else None,
        transmission=rows[0]["transmission"] if rows else None,
        confidence=proposal.confidence,
        needs_evidence=proposal.needs_evidence,
        rationale=proposal.rationale,
        uncertainties=list(proposal.uncertainties),
        evidence=list(proposal.evidence),
        source=MappingSource(
            title=source.title,
            publisher=source.publisher,
            url=source.url,
            published=source.published,
            published_basis=source.published_basis,
            market_basis=source.market_basis,
            content_sha256=document.sha256,
            has_local_copy=(files.specs_dir / document.file_name).is_file(),
            caveats=list(document.document_notes),
        ),
        claims=[
            MappingClaim(
                spec_key=row["spec_key"],
                label=SPEC_KEYS.get(row["spec_key"], row["spec_key"]),
                value=format_value(row),
                original_text=row["original_text"],
                original_unit=row["original_unit"],
                page_number=row["page_number"],
                source_locator=row["source_locator"],
                extraction_method=row["extraction_method"],
                note=row["extraction_note"],
                held_because=document.unclear.get(row["spec_key"]),
            )
            for row in rows
        ],
        dependents=Dependents(
            pending=sum(d["review_status"] == "unreviewed" for d in dependents),
            verified=sum(d["review_status"] == "verified" for d in dependents),
            rejected=sum(d["review_status"] == "rejected" for d in dependents),
        ),
        history=[
            MappingDecision(
                decision=entry["decision"],
                reviewer=entry["reviewer"],
                decided_at=entry["decided_at"],
                reason=entry["reason"],
                reviewer_evidence=json.loads(entry["basis"])["reviewer_evidence"],
                effect=_describe(json.loads(entry["effect"])),
            )
            for entry in history
        ],
    )
    # Changes whenever the proposal, its claims, its decisions or what depends on it change.
    state = json.dumps([mapping.model_dump_json(), len(history)])
    return mapping.model_copy(
        update={"version": hashlib.sha256(state.encode()).hexdigest()[:16]}
    )


def _quarantined(
    connection: sqlite3.Connection, files: MappingFiles, research: ResearchRows
) -> list[tuple[str, QuarantinedClaim]]:
    """Research claims that are not in the main database, with the model they belong to."""
    held = []
    models = {
        row["id"]: (row["slug"], f"{row['make']} {row['name']}")
        for row in connection.execute("SELECT id, slug, make, name FROM vehicle_model")
    }
    by_hash = {document.sha256: document for document in files.documents}
    present = {
        (row["content_sha256"], row["trim_name"], row["spec_key"], row["page_number"])
        for row in connection.execute(CLAIMS)
    }
    mapped = approved_mappings(connection)
    for (sha256, trim), rows in research.items():
        document = by_hash.get(sha256)
        for row in rows:
            if (sha256, trim, row["spec_key"], row["page_number"]) in present:
                continue
            open_year = document and not document.year_printed and (sha256, trim) not in mapped
            unclear = document and document.unclear.get(row["spec_key"])
            slug, model = models[row["vehicle_model_id"]]
            held.append(
                (
                    slug,
                    QuarantinedClaim(
                        model=model,
                        variant=trim
                        if open_year
                        else f"{mapped.get((sha256, trim), row['model_year'])} {trim}",
                        label=SPEC_KEYS.get(row["spec_key"], row["spec_key"]),
                        value=format_value(row),
                        reason=NO_PRINTED_YEAR if open_year else unclear or NOT_IMPORTED,
                    ),
                )
            )
    return held


def load_overview(
    connection: sqlite3.Connection, files: MappingFiles, claims_db: Path
) -> MappingOverview:
    research = _research_rows(claims_db)
    counts = {
        row["slug"]: ModelCounts(slug=row["slug"], model=f"{row['make']} {row['name']}")
        for row in connection.execute("SELECT slug, make, name FROM vehicle_model ORDER BY id")
    }
    for row in connection.execute(
        """
        SELECT m.slug, s.review_status, count(*) AS number FROM technical_specification s
        JOIN vehicle_variant v ON v.id = s.vehicle_variant_id
        JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE s.availability = 'documented' GROUP BY m.slug, s.review_status
        """
    ):
        own = counts[row["slug"]]
        own.imported += row["number"]
        name = "pending" if row["review_status"] == "unreviewed" else row["review_status"]
        setattr(own, name, row["number"])
    held = _quarantined(connection, files, research)
    for slug, _ in held:
        counts[slug].quarantined += 1
    return MappingOverview(
        claims_available=claims_db.is_file(),
        counts=list(counts.values()),
        mappings=[_mapping(connection, files, p, research) for p in files.proposals],
        quarantined=[claim for _, claim in held],
    )


def _plan(
    connection: sqlite3.Connection,
    files: MappingFiles,
    document: ResearchDocument,
    trim: str,
    claims_db: Path,
    read: Reader,
) -> Plan:
    """What the approved column brings in. Other columns of the sheet are left out."""
    claims = connect_read_only(claims_db)
    try:
        plan = build_plan(
            claims, connection, files.manifest, files.specs_dir, documents=(document,), read=read
        )
    finally:
        claims.close()
    batches = []
    for batch in plan.batches:
        own = tuple(v for v in batch.document.variants if v.trim == trim)
        if own:
            batches.append(replace(batch, document=replace(batch.document, variants=own)))
    return Plan(
        tuple(
            c
            for c in plan.claims
            if c.identity.trim == trim and c.identity.model_slug == document.model_slug
            and c.source == document.title
        ),
        tuple(batches),
    )


def _approve(
    connection: sqlite3.Connection,
    files: MappingFiles,
    proposal: MappingProposal,
    claims_db: Path,
    read: Reader,
) -> dict:
    document = files.document(proposal)
    plan = _plan(connection, files, document, proposal.trim, claims_db, read)
    held = [c for c in plan.claims if c.value and not c.moves]
    if not any(c.value and c.moves for c in plan.claims):
        reasons = dict.fromkeys(reason for c in held for reason in c.reasons)
        raise MappingRefused(f"No claim can be imported: {'; '.join(reasons) or 'none was read'}.")
    column = (document.sha256, proposal.trim, proposal.model_year)
    before = {row["id"] for row in _dependents(connection, *column)}
    apply_plan(connection, plan)
    after = [r for r in _dependents(connection, *column) if r["availability"] == "documented"]
    return {
        "imported": sum(row["id"] not in before for row in after),
        "kept": sum(row["id"] in before for row in after),
        "held": [
            f"{SPEC_KEYS.get(c.spec_key, c.spec_key)}: {'; '.join(c.reasons)}" for c in held
        ],
    }


def _reverse(
    connection: sqlite3.Connection,
    document: ResearchDocument,
    proposal: MappingProposal,
    reviewer: Reviewer,
    decided_at: str,
    reason: str,
) -> dict:
    """Take the claims back. Only rows that no person ever decided on are removed."""
    rows = _dependents(connection, document.sha256, proposal.trim, proposal.model_year)
    if verified := [_label(row) for row in rows if row["review_status"] == "verified"]:
        raise MappingRefused(
            f"{len(verified)} verified values depend on this mapping. Reopen them first: "
            f"{'; '.join(verified)}."
        )
    variants = {row["vehicle_variant_id"] for row in rows}
    for table in ("market_listing", "owner_review", "golden_case_variant"):
        for variant_id in variants:
            if connection.execute(
                f"SELECT 1 FROM {table} WHERE vehicle_variant_id = ?", (variant_id,)
            ).fetchone():
                raise MappingRefused(f"Records in {table} are linked to this variant.")
    decided = {
        row[0]
        for row in connection.execute(
            "SELECT DISTINCT technical_specification_id FROM specification_decision"
        )
    }
    returned, marked, kept_rejected = [], [], 0
    for row in rows:
        if row["review_status"] == "rejected":
            kept_rejected += 1
        elif row["id"] in decided:
            # Its history must stay, but nobody should verify it under this year by mistake.
            record(
                connection, row, "rejected", reviewer, decided_at, f"Mapping reversed: {reason}"
            )
            marked.append(_label(row))
        else:
            connection.execute("DELETE FROM technical_specification WHERE id = ?", (row["id"],))
            if row["availability"] == "documented":
                returned.append(_label(row))
    sources = {row["evidence_source_id"] for row in rows}
    for variant_id in variants:  # a variant without claims would block a later, correct one
        connection.execute(
            """
            DELETE FROM vehicle_variant WHERE id = ? AND review_status = 'unreviewed'
              AND id NOT IN (SELECT vehicle_variant_id FROM technical_specification)
            """,
            (variant_id,),
        )
    for source_id in sources:
        connection.execute(
            """
            DELETE FROM evidence_source WHERE id = ? AND review_status = 'unreviewed'
              AND id NOT IN (SELECT evidence_source_id FROM technical_specification)
              AND id NOT IN (SELECT evidence_source_id FROM vehicle_variant
                             WHERE evidence_source_id IS NOT NULL)
              AND id NOT IN (SELECT evidence_source_id FROM golden_case_evidence)
            """,
            (source_id,),
        )
    return {"returned": returned, "marked_rejected": marked, "kept_rejected": kept_rejected}


def _check_approval(
    connection: sqlite3.Connection,
    document: ResearchDocument,
    proposal: MappingProposal,
    request: MappingRequest,
) -> None:
    if bool(request.evidence_url) != bool(request.evidence_quote):
        raise MappingRefused("Give both the address and the exact words that state the year.")
    if request.evidence_quote and not states_year(request.evidence_quote, proposal.model_year):
        raise MappingRefused(f"The quoted words do not contain {proposal.model_year}.")
    if proposal.needs_evidence and not request.evidence_quote:
        raise MappingRefused(
            f"Nothing found so far states the model year {proposal.model_year}. To approve, give "
            "the address of a page or document that does, and its exact words."
        )
    other = connection.execute(
        """
        SELECT model_year FROM mapping_decision WHERE decision = 'approved' AND id IN (
            SELECT max(id) FROM mapping_decision WHERE content_sha256 = ? AND trim_name = ?
            GROUP BY model_year)
        """,
        (document.sha256, proposal.trim),
    ).fetchone()
    if other:
        raise MappingRefused(
            f"This column is already mapped to {other['model_year']}. Reverse that mapping first."
        )


def decide_mapping(
    connection: sqlite3.Connection,
    files: MappingFiles,
    claims_db: Path,
    mapping_id: str,
    request: MappingRequest,
    reviewer: Reviewer,
) -> MappingResult:
    """Apply one explicit human decision with everything it entails, or change nothing."""
    proposal = next((p for p in files.proposals if p.id == mapping_id), None)
    if proposal is None:
        raise MappingNotFound
    document = files.document(proposal)
    read = files.read
    if request.decision == "approved":
        if not claims_db.is_file():
            raise MappingRefused("The research database is missing. Run the claims import first.")
        path = files.specs_dir / document.file_name
        if not path.is_file():
            raise MappingRefused("There is no local copy of the sheet to check the claims against.")
        try:
            fresh = files.read(path, document)  # slow, so before taking the write lock
        except ExtractionError as error:
            raise MappingRefused(f"The local copy cannot be read as expected: {error}.") from None

        def read(_path: Path, _document: ResearchDocument):  # noqa: ANN202
            return fresh

    research = _research_rows(claims_db)
    reason = request.reason or None
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        current = _mapping(connection, files, proposal, research)
        target = "pending" if request.decision == "reversed" else request.decision
        if current.status == target:
            return MappingResult(status=current.status, changed=False, effect="nothing changed")
        if current.version != request.version:
            raise MappingRefused("This mapping changed since it was loaded. Check it again.")
        if request.decision != "reversed" and current.status != "pending":
            raise MappingRefused(f"This mapping is already {current.status}. Reverse it first.")
        decided_at = now()
        if request.decision == "approved":
            _check_approval(connection, document, proposal, request)
        elif request.decision == "reversed" and not reason:
            raise MappingRefused("Say why the decision is reversed.")
        own = (
            {"url": request.evidence_url, "quote": request.evidence_quote}
            if request.decision == "approved" and request.evidence_quote
            else None
        )
        basis = {"proposal": proposal.model_dump(mode="json"), "reviewer_evidence": own}
        # Recorded first, because the import only accepts a year that a person approved.
        decision_id = connection.execute(
            """
            INSERT INTO mapping_decision (content_sha256, trim_name, model_slug, model_year,
                decision, reviewer_id, decided_at, reason, basis, effect)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '{}')
            """,
            (
                document.sha256,
                proposal.trim,
                document.model_slug,
                proposal.model_year,
                request.decision,
                reviewer.id,
                decided_at,
                reason,
                json.dumps(basis, ensure_ascii=False),
            ),
        ).lastrowid
        effect: dict = {}
        if request.decision == "approved":
            effect = _approve(connection, files, proposal, claims_db, read)
        elif request.decision == "reversed" and current.status == "approved":
            effect = _reverse(connection, document, proposal, reviewer, decided_at, reason or "")
        connection.execute(
            "UPDATE mapping_decision SET effect = ? WHERE id = ?",
            (json.dumps(effect, ensure_ascii=False), decision_id),
        )
    return MappingResult(status=target, changed=True, effect=_describe(effect))
