"""Move research claims to the main database, where people review them.

A claim moves only if its exact variant and its source are certain. The model year is certain if
the sheet prints it or a person approved a source mapping for that column (see mappings.py). The
rest stays in the research database, with the reasons. Nothing is ever stored as verified, and records that a
person has decided on are left alone (see app/ingestion/store.py).
"""

import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from app.ingestion.extract import (
    ExtractedDocument,
    ExtractedSpec,
    ExtractedVariant,
    ExtractionError,
)
from app.ingestion.report import format_value
from app.ingestion.store import GENERATION, MARKET, SOURCE_TYPE, save_document
from app.research.claims import extract_document
from app.research.documents import DOCUMENTS, ResearchDocument
from app.research.manifest import Manifest

Reader = Callable[[Path, ResearchDocument], ExtractedDocument]

NO_PRINTED_YEAR = "the model year is an assumption: the sheet does not print it"
MAPPED_YEAR = (
    "The sheet prints no model year. A person approved the year of each variant; the evidence is "
    "under 'Source mappings' in the review."
)
NO_DOCUMENT = "the source is not one of the known research documents"
NO_FILE = "there is no local copy, so its hash cannot be checked"
OTHER_ADDRESS = "the address or publisher is not the one in the manifest"
OTHER_MARKET = "the evidence is not for Argentina"
OTHER_IDENTITY = (
    "the model, year, engine, gearbox and trim are not exactly those of one column of the sheet"
)
NOT_IN_THE_FILE = "the claim is not exactly what the file gives when it is read again"
REJECTED = "a person rejected it in the research database"


@dataclass(frozen=True)
class Identity:
    """Everything that makes a variant exact. A trim name is only one part."""

    model_slug: str
    generation: str
    model_year: int
    engine: str
    transmission: str
    trim: str
    market: str

    @property
    def lookalike(self) -> tuple[str, int, str]:
        """Two identities that share this may be one car described in two ways."""
        return self.model_slug, self.model_year, self.trim.casefold()

    @property
    def label(self) -> str:
        return f"{self.model_year} {self.trim} ({self.engine}; {self.transmission})"


@dataclass(frozen=True)
class Claim:
    """One row of the research database."""

    identity: Identity
    source: str
    spec_key: str
    value: str  # empty if the source does not give the field
    reasons: tuple[str, ...]  # why it stays out; empty if it moves

    @property
    def moves(self) -> bool:
        return not self.reasons


@dataclass(frozen=True)
class Batch:
    """The part of one document that moves, with where it came from."""

    document: ExtractedDocument
    url: str
    publisher: str
    captured_at: str
    extracted_at: str


@dataclass(frozen=True)
class Plan:
    claims: tuple[Claim, ...] = ()
    batches: tuple[Batch, ...] = field(default=())


IDENTITY_COLUMNS = """
    m.slug AS model_slug, v.generation, v.model_year, v.engine, v.transmission,
    v.trim_name AS trim, v.market_code AS market
"""


def _identity(row: sqlite3.Row) -> Identity:
    return Identity(**{name: row[name] for name in Identity.__dataclass_fields__})


def _identities(connection: sqlite3.Connection) -> set[Identity]:
    return {
        _identity(row)
        for row in connection.execute(
            f"SELECT {IDENTITY_COLUMNS} FROM vehicle_variant v"
            " JOIN vehicle_model m ON m.id = v.vehicle_model_id"
        )
    }


def approved_mappings(connection: sqlite3.Connection) -> dict[tuple[str, str], int]:
    """The model year a person approved for a column, by document hash and trim."""
    exists = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'mapping_decision'"
    if connection.execute(exists).fetchone() is None:  # a database not upgraded yet
        return {}
    return {
        (row["content_sha256"], row["trim_name"]): row["model_year"]
        for row in connection.execute(
            """
            SELECT content_sha256, trim_name, model_year FROM mapping_decision
            WHERE decision = 'approved' AND id IN (
                SELECT max(id) FROM mapping_decision GROUP BY content_sha256, trim_name, model_year)
            """
        )
    }


def _same_claim(row: sqlite3.Row, spec: ExtractedSpec) -> bool:
    """The measurement condition is left out: what moves is `spec`, which has it from the sheet."""
    value = spec.value
    return (
        row["availability"],
        row["value_number"],
        row["value_text"],
        row["unit"],
        row["original_text"],
        row["original_unit"],
        row["page_number"],
        row["source_locator"],
        row["source_excerpt"],
        row["extraction_method"],
        row["extraction_note"],
    ) == (
        "documented" if value else "missing",
        value and value.number,
        value and value.text,
        value and value.unit,
        value and value.original_text,
        value and value.original_unit,
        spec.page,
        spec.locator,
        spec.excerpt,
        spec.method,
        spec.note,
    )


def _source_reasons(
    row: sqlite3.Row,
    document: ResearchDocument | None,
    manifest: Manifest,
    specs_dir: Path,
    read: Reader,
) -> tuple[list[str], ExtractedDocument | None]:
    if document is None:
        return [NO_DOCUMENT], None
    source = next(s for m in manifest.models for s in m.sources if s.id == document.source_id)
    reasons = []
    if (row["url"], row["publisher"]) != (source.url, source.publisher):
        reasons.append(OTHER_ADDRESS)
    if row["market_code"] != MARKET:
        reasons.append(OTHER_MARKET)
    path = specs_dir / document.file_name
    if not path.is_file():
        return [*reasons, NO_FILE], None
    try:
        return reasons, read(path, document)
    except ExtractionError as error:
        return [*reasons, f"the file cannot be read as expected: {error}"], None


def _collision(identity: Identity, known: set[Identity]) -> list[str]:
    return [
        f"the same year and trim also exists as {other.engine}; {other.transmission} "
        f"(generation: {other.generation}). A person has to say if it is the same car"
        for other in sorted(known, key=str)
        if other != identity and other.lookalike == identity.lookalike
    ]


def build_plan(
    claims_db: sqlite3.Connection,
    main_db: sqlite3.Connection,
    manifest: Manifest,
    specs_dir: Path,
    *,
    documents: tuple[ResearchDocument, ...] = DOCUMENTS,
    read: Reader = extract_document,
) -> Plan:
    """Decide what moves. Reads both databases and writes to neither."""
    by_hash = {document.sha256: document for document in documents}
    mapped = approved_mappings(main_db)
    known = _identities(claims_db) | _identities(main_db)
    claims: list[Claim] = []
    batches: list[Batch] = []
    for source in claims_db.execute(
        "SELECT * FROM evidence_source WHERE source_type = ? ORDER BY id", (SOURCE_TYPE,)
    ).fetchall():
        document = by_hash.get(source["content_sha256"])
        shared, fresh = _source_reasons(source, document, manifest, specs_dir, read)
        columns = {} if fresh is None else _columns(fresh)
        moving: dict[Identity, list[ExtractedSpec]] = defaultdict(list)
        years: dict[Identity, int] = {}
        times = []
        for row in claims_db.execute(
            f"""
            SELECT s.*, {IDENTITY_COLUMNS}
            FROM technical_specification s
            JOIN vehicle_variant v ON v.id = s.vehicle_variant_id
            JOIN vehicle_model m ON m.id = v.vehicle_model_id
            WHERE s.evidence_source_id = ? ORDER BY s.vehicle_variant_id, s.id
            """,
            (source["id"],),
        ):
            in_sheet = identity = _identity(row)  # with the year the research assumed
            reasons = []
            if document and not document.year_printed:
                year = mapped.get((document.sha256, identity.trim))
                if year is None:
                    reasons.append(NO_PRINTED_YEAR)
                else:
                    identity = replace(identity, model_year=year)
            reasons += [*shared, *_collision(identity, known)]
            column = columns.get(in_sheet)
            spec = None
            if fresh is not None and column is None:
                reasons.append(OTHER_IDENTITY)
            elif column is not None:
                spec = next((s for s in column.specs if s.key == row["spec_key"]), None)
                if spec is None or not _same_claim(row, spec):
                    reasons.append(NOT_IN_THE_FILE)
            if row["review_status"] == "rejected":
                reasons.append(REJECTED)
            documented = row["availability"] == "documented"
            if document and documented and row["spec_key"] in document.unclear:
                reasons.append(document.unclear[row["spec_key"]])
            claims.append(
                Claim(
                    identity,
                    source["title"] or source["url"],
                    row["spec_key"],
                    format_value(row) if documented else "",
                    tuple(dict.fromkeys(reasons)),
                )
            )
            if not reasons and spec is not None:
                moving[in_sheet].append(spec)
                years[in_sheet] = identity.model_year
                times.append(row["extracted_at"])
        if moving and fresh is not None:
            variants = tuple(
                replace(columns[i], specs=tuple(s), model_year=years[i]) for i, s in moving.items()
            )
            profile = fresh.profile
            if document and not document.year_printed:
                # The research's guess about the year must not travel with the approved one.
                notes = (n for n in profile.document_notes if n != document.year_note)
                profile = replace(profile, document_notes=(MAPPED_YEAR, *notes))
            batches.append(
                Batch(
                    ExtractedDocument(profile, variants),
                    source["url"],
                    source["publisher"],
                    source["captured_at"],
                    max(times),
                )
            )
    return Plan(tuple(claims), tuple(batches))


def _columns(document: ExtractedDocument) -> dict[Identity, ExtractedVariant]:
    return {
        Identity(
            document.profile.model_slug,
            GENERATION,
            variant.model_year,
            variant.engine,
            variant.transmission,
            variant.trim,
            MARKET,
        ): variant
        for variant in document.variants
    }


def apply_plan(connection: sqlite3.Connection, plan: Plan) -> Counter[str]:
    """Store what moves, always unreviewed. The caller owns the transaction."""
    outcome: Counter[str] = Counter()
    for batch in plan.batches:
        outcome += save_document(
            connection,
            batch.document,
            source_url=batch.url,
            captured_at=batch.captured_at,
            extracted_at=batch.extracted_at,
            publisher=batch.publisher,
        )
    return outcome


@dataclass(frozen=True)
class ListingLinks:
    total: int
    linked: int
    problems: tuple[str, ...]


def check_listings(
    connection: sqlite3.Connection, manifest: Manifest, slug: str
) -> ListingLinks:
    """Check the links of one model's adverts. It never creates one."""
    expected = {
        listing.url: model.slug for model in manifest.models for listing in model.listings
    }
    problems = []
    rows = connection.execute(
        """
        SELECT l.*, e.url, v.model_year, v.vehicle_model_id AS variant_model_id
        FROM market_listing l JOIN vehicle_model m ON m.id = l.vehicle_model_id
        JOIN evidence_source e ON e.id = l.evidence_source_id
        LEFT JOIN vehicle_variant v ON v.id = l.vehicle_variant_id
        WHERE m.slug = ? ORDER BY l.id
        """,
        (slug,),
    ).fetchall()
    for row in rows:
        name = f"advert {row['id']}"
        if expected.get(row["url"], slug) != slug:
            problems.append(f"{name} belongs to {expected[row['url']]} in the manifest")
        if row["vehicle_variant_id"] is None:
            continue
        if row["variant_model_id"] != row["vehicle_model_id"]:
            problems.append(f"{name} is linked to a variant of another model")
        if row["advertised_year"] != row["model_year"]:
            problems.append(f"{name} is linked to a variant of another year")
    linked = sum(row["vehicle_variant_id"] is not None for row in rows)
    return ListingLinks(len(rows), linked, tuple(problems))
