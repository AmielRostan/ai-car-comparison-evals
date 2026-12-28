"""Read-only, deterministic evidence retrieval.

Only values that a person verified leave this module. For anything else, what leaves is
that the value is unconfirmed: never the value, nor the page that prints it.

Reads vehicle tables only. It never opens the golden dataset, whose reference
answers must not reach the assistant.
"""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from app.chat import topics, vehicles
from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant
from app.schemas.chat import Evidence, EvidenceClaim
from app.wording import MEASUREMENT_CONDITIONS, NO_TRIM_NOTE, SPANISH_WORDING

UNIT_WORDS = {"cylinders": "cilindros", "L/100km": "L/100 km"}


@dataclass(frozen=True)
class Request:
    """What a question asks for, as far as the vocabulary can tell."""

    variant_ids: tuple[int, ...]
    spec_keys: tuple[str, ...]
    compares: bool
    other_topics: tuple[str, ...]
    not_covered: tuple[str, ...]  # vehicles named in the question that we do not hold
    trims_alone: tuple[str, ...] = ()  # trims named without saying of which model
    in_order: tuple[int, ...] = ()  # the same variants, as the question names them
    subjects: tuple[str, ...] = ()  # broad words, such as "capacidad"
    with_listings: bool = False  # adverts answer the rest of the question
    unknown_item: bool = False  # it also asks for something that nobody recognized


@dataclass(frozen=True)
class Retrieval:
    request: Request
    catalog: tuple[CatalogVariant, ...]
    evidence: tuple[Evidence, ...] = field(default=())
    source_files: dict[int, str] = field(default_factory=dict)  # local file name by source id

    def variants(self, ids: list[int] | tuple[int, ...]) -> list[CatalogVariant]:
        return [variant for variant in self.catalog if variant.id in ids]

    def of_kind(self, kind: str) -> list[Evidence]:
        return [item for item in self.evidence if item.kind == kind]


def load_catalog(connection: sqlite3.Connection) -> tuple[CatalogVariant, ...]:
    """Every exact variant with at least one value that a person verified.

    Imported variants that nobody has reviewed do not exist for the assistant.
    """
    rows = connection.execute(
        """
        SELECT v.id, m.make, m.name AS model, v.model_year, v.trim_name AS trim
        FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE v.id IN (SELECT vehicle_variant_id FROM technical_specification
                       WHERE review_status = 'verified')
        ORDER BY v.id
        """
    ).fetchall()
    return vehicles.tell_apart(
        [CatalogVariant(r["id"], r["make"], r["model"], r["model_year"], r["trim"]) for r in rows],
        [_details(connection, row["id"]) for row in rows],
    )


def _details(connection: sqlite3.Connection, variant_id: int) -> str:
    """What tells a variant from its twin. The engine text of the variant itself is unreviewed."""
    verified = connection.execute(
        """
        SELECT * FROM technical_specification
        WHERE vehicle_variant_id = ? AND review_status = 'verified'
          AND spec_key IN ('engine_displacement', 'horsepower', 'transmission')
        ORDER BY spec_key
        """,
        (variant_id,),
    )
    return ", ".join([f"variante {variant_id}", *(display_value(row) for row in verified)])


def _requested_keys(text: str, everything: str = vocab.EVERYTHING) -> tuple[str, ...]:
    text = topics.requested_text(text)
    keys = {key for key, pattern in vocab.FIELD_PATTERNS.items() if re.search(pattern, text)}
    if re.search(r"\bextraurban", text) and not re.search(r"(?<!extra)urban|\bciudad", text):
        keys.discard("fuel_consumption_urban")
    asks_consumption = re.search(r"\bconsum|\bgasta|\bl/100", text)
    if asks_consumption and not keys & set(vocab.CONSUMPTION):
        keys |= set(vocab.CONSUMPTION)
    for pattern, broad in vocab.BROAD_PATTERNS.items():
        if re.search(pattern, text):
            keys |= set(broad)
    for subject in topics.subjects_of(text):
        keys |= set(topics.SUBJECTS[subject][1])
    if not keys and re.search(everything, text):
        keys = set(vocab.LABELS)
    return tuple(key for key in vocab.LABELS if key in keys)


def interpret(
    question: str,
    catalog: tuple[CatalogVariant, ...],
    uncovered: tuple[CatalogVariant, ...],
    listed_models: frozenset[str] | None = None,
) -> Request:
    """`listed_models`: those of the adverts found, if the question is about adverts too."""
    with_listings = listed_models is not None
    text = vehicles.canonical(question)
    mentions = vehicles.find_mentions(text, catalog, uncovered)
    ids = set().union(*(m.variant_ids for m in mentions)) if mentions else set()
    not_covered = [
        f"{m.model} {vehicles.show_trim(m.trim or '')}".strip()
        for m in mentions
        if m.model and not m.variant_ids
    ]
    unknown = {v.model for v in uncovered}
    for year, model in vocab.find_years(text, (*catalog, *uncovered)):
        candidates = [v for v in catalog if model in (None, v.model)]
        if with_listings and model is None:
            continue  # the year of an advert
        if model not in unknown and year not in {v.model_year for v in candidates}:
            not_covered.append(f"{model} {year}" if model else f"modelos {year}")
            ids -= {v.id for v in candidates}
    asked = vehicles.blank_trims(text, catalog)
    keys = _requested_keys(asked, topics.TECHNICAL if with_listings else vocab.EVERYTHING)
    if not mentions and not not_covered and keys:
        # "¿Cuál tiene más baúl?" is about every vehicle we hold, or every one advertised.
        ids = {v.id for v in catalog if not with_listings or v.model in listed_models}
    if with_listings and not keys:
        ids, not_covered = set(), []  # nothing technical was asked
    other_topics = topics.not_held(topics.requested_text(text))
    if with_listings:
        other_topics = tuple(topic for topic in other_topics if topic not in topics.BUYING)
    named = [i for m in mentions for i in sorted(m.variant_ids) if i in ids]
    return Request(
        variant_ids=tuple(v.id for v in catalog if v.id in ids),
        spec_keys=keys,
        compares=len(ids) > 1 and (len(mentions) > 1 or bool(re.search(vocab.COMPARISON, text))),
        other_topics=other_topics,
        with_listings=with_listings,
        not_covered=tuple(dict.fromkeys(not_covered)),
        trims_alone=tuple(
            dict.fromkeys(vehicles.show_trim(m.trim) for m in mentions if m.trim and not m.model)
        ),
        in_order=tuple(dict.fromkeys([*named, *(v.id for v in catalog if v.id in ids)])),
        subjects=topics.subjects_of(topics.requested_text(asked)),
        unknown_item=topics.has_unknown_item(topics.requested_text(text), (*catalog, *uncovered)),
    )


def display_value(row: sqlite3.Row) -> str:
    """The value in Spanish. Printed text is used only when no wording is defined."""
    unit = UNIT_WORDS.get(row["unit"], row["unit"])
    if row["value_number"] is not None:
        value = f"{vocab.format_number(row['value_number'])} {unit or ''}".strip()
        if row["original_unit"] and row["original_unit"] == "kgfm":
            printed = re.sub(r"^(\d+)\.(\d)$", r"\1,\2", row["original_text"])  # some print 23.0
            value += f" ({printed} kgfm en la ficha)"
        return value
    if row["spec_key"] == "torque_rpm" and re.fullmatch(r"\d+(-\d+)?", row["value_text"]):
        speeds = (vocab.format_number(float(n)) for n in row["value_text"].split("-"))
        return f"{' a '.join(speeds)} rpm"
    wording = SPANISH_WORDING.get((row["spec_key"], row["value_text"]))
    return wording or " ".join(str(row["original_text"] or row["value_text"]).split())[:80]


def _claim(row: sqlite3.Row) -> EvidenceClaim:
    """The notes and reasons of a reviewer stay behind: only the printed condition is public."""
    code = row["measurement_condition"] if row["review_status"] == "verified" else None
    return EvidenceClaim(
        value=display_value(row) if row["review_status"] == "verified" else "",
        review_status=row["review_status"],
        source_id=row["evidence_source_id"],
        source_title=row["title"] or row["file_name"] or "Fuente sin título",
        source_url=row["url"],
        page_number=row["page_number"],
        names_no_trim=NO_TRIM_NOTE in (row["extraction_note"] or ""),
        # An unknown code goes on as it is, and the guardrails hold the value back.
        condition=code and MEASUREMENT_CONDITIONS.get(code, code),
    )


def _classify(rows: list[sqlite3.Row]) -> list[tuple[str, list[EvidenceClaim]]]:
    """Turn every live record about one field of one variant into evidence.

    Only a verified claim is a fact. A pending claim that contradicts another live claim is
    a dispute, and a pending claim on its own is pending. Both are reported without claims.
    """
    documented = [row for row in rows if row["availability"] == "documented"]
    verified = [row for row in documented if row["review_status"] == "verified"]
    values = {(row["value_number"], row["value_text"], row["unit"]) for row in documented}
    result = [("fact", [_claim(row)]) for row in verified]
    if len(values) > 1:
        result.append(("disputed", []))
    elif documented and not verified:
        result.append(("pending", []))
    if not documented:
        # Keeps the consulted source, so that the gap can be cited.
        result.append(("missing", [_claim(row) for row in rows]))
    return result


def retrieve(
    connection: sqlite3.Connection, question: str, listed_models: frozenset[str] | None = None
) -> Retrieval:
    catalog = load_catalog(connection)
    covered = {variant.model for variant in catalog}
    uncovered = tuple(
        vehicles.not_covered(row["make"], row["name"])
        for row in connection.execute("SELECT make, name FROM vehicle_model ORDER BY id")
        if row["name"] not in covered
    )
    request = interpret(question, catalog, uncovered, listed_models)
    marks = ", ".join("?" for _ in request.variant_ids)
    records: dict[tuple[str, int], list[sqlite3.Row]] = defaultdict(list)
    source_files: dict[int, str] = {}
    for row in connection.execute(
        f"""
        SELECT s.*, e.title, e.file_name, e.url
        FROM technical_specification s JOIN evidence_source e ON e.id = s.evidence_source_id
        WHERE s.vehicle_variant_id IN ({marks}) AND s.review_status <> 'rejected'
        ORDER BY s.id
        """,
        request.variant_ids,
    ):
        records[row["spec_key"], row["vehicle_variant_id"]].append(row)
        if row["file_name"]:
            source_files[row["evidence_source_id"]] = row["file_name"]

    # Trims of one model and year that share a value and source become one piece of evidence.
    models = {v.id: (v.make, v.model, v.model_year) for v in catalog}
    groups: dict[tuple, tuple[str, str, list[EvidenceClaim], list[int]]] = {}
    for key in request.spec_keys:
        for variant_id in request.variant_ids:
            found = _classify(records[key, variant_id])
            settled = any(kind == "fact" for kind, _ in found)
            for kind, claims in found:
                signature = (
                    (key, kind, settled, *models[variant_id])
                    + tuple(c.model_dump_json() for c in claims)
                )  # fmt: skip
                groups.setdefault(signature, (key, kind, claims, []))[3].append(variant_id)
    evidence = tuple(
        Evidence(
            id=f"E{number}",
            kind=kind,
            spec_key=key,
            label=vocab.LABELS[key],
            variant_ids=ids,
            claims=claims,
        )
        for number, (key, kind, claims, ids) in enumerate(groups.values(), start=1)
    )
    return Retrieval(request, catalog, evidence, source_files)
