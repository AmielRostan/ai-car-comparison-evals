"""Read-only, deterministic evidence retrieval.

Reads vehicle tables only. It never opens the golden dataset, whose reference
answers must not reach the assistant.
"""

import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant
from app.schemas.chat import Evidence, EvidenceClaim
from app.wording import NO_TRIM_NOTE, SPANISH_WORDING

UNIT_WORDS = {"cylinders": "cilindros", "L/100km": "L/100 km"}


@dataclass(frozen=True)
class Request:
    """What a question asks for, as far as the vocabulary can tell."""

    variant_ids: tuple[int, ...]
    spec_keys: tuple[str, ...]
    compares: bool
    other_topics: tuple[str, ...]
    not_covered: tuple[str, ...]  # vehicles named in the question that we do not hold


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
    return tuple(
        CatalogVariant(**dict(row))
        for row in connection.execute(
            """
            SELECT v.id, m.make, m.name AS model, v.model_year, v.trim_name AS trim
            FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
            WHERE v.id IN (SELECT vehicle_variant_id FROM technical_specification)
            ORDER BY v.id
            """
        )
    )


def _requested_keys(text: str) -> tuple[str, ...]:
    keys = {key for key, pattern in vocab.FIELD_PATTERNS.items() if re.search(pattern, text)}
    if re.search(r"\bextraurban", text) and not re.search(r"(?<!extra)urban|\bciudad", text):
        keys.discard("fuel_consumption_urban")
    asks_consumption = re.search(r"\bconsum|\bgasta|\bl/100", text)
    if asks_consumption and not keys & set(vocab.CONSUMPTION):
        keys |= set(vocab.CONSUMPTION)
    for pattern, broad in vocab.BROAD_PATTERNS.items():
        if re.search(pattern, text):
            keys |= set(broad)
    if not keys and re.search(vocab.EVERYTHING, text):
        keys = set(vocab.LABELS)
    return tuple(key for key in vocab.LABELS if key in keys)


def interpret(
    question: str, catalog: tuple[CatalogVariant, ...], uncovered_models: list[str]
) -> Request:
    text = vocab.normalize(question)
    mentions = vocab.find_mentions(text, catalog)
    ids = set().union(*(m.variant_ids for m in mentions)) if mentions else set()
    not_covered = [f"{m.model} {m.trim.title()}".strip() for m in mentions if not m.variant_ids and m.trim]
    for year, model in vocab.find_years(text, catalog):
        candidates = [v for v in catalog if model in (None, v.model)]
        if year not in {v.model_year for v in candidates}:
            not_covered.append(f"{model} {year}" if model else f"modelos {year}")
            ids -= {v.id for v in candidates}
    not_covered += [
        model for model in uncovered_models if re.search(rf"\b{re.escape(vocab.normalize(model))}\b", text)
    ]
    keys = _requested_keys(text)
    if not mentions and not not_covered and keys:
        ids = {v.id for v in catalog}  # "¿Cuál tiene más baúl?" is about every vehicle we hold
    return Request(
        variant_ids=tuple(v.id for v in catalog if v.id in ids),
        spec_keys=keys,
        compares=len(ids) > 1 and (len(mentions) > 1 or bool(re.search(vocab.COMPARISON, text))),
        other_topics=tuple(
            topic for pattern, topic in vocab.OTHER_TOPICS.items() if re.search(pattern, text)
        ),
        not_covered=tuple(dict.fromkeys(not_covered)),
    )


def display_value(row: sqlite3.Row) -> str:
    """The value in Spanish. Printed text is used only when no wording is defined."""
    unit = UNIT_WORDS.get(row["unit"], row["unit"])
    if row["value_number"] is not None:
        value = f"{vocab.format_number(row['value_number'])} {unit or ''}".strip()
        if row["original_unit"] and row["original_unit"] == "kgfm":
            value += f" ({row['original_text']} kgfm en la ficha)"
        return value
    if row["spec_key"] == "torque_rpm" and re.fullmatch(r"\d+-\d+", row["value_text"]):
        low, high = (vocab.format_number(float(n)) for n in row["value_text"].split("-"))
        return f"{low} a {high} rpm"
    wording = SPANISH_WORDING.get((row["spec_key"], row["value_text"]))
    return wording or " ".join(str(row["original_text"] or row["value_text"]).split())[:80]


def _claim(row: sqlite3.Row) -> EvidenceClaim:
    documented = row["availability"] == "documented"
    return EvidenceClaim(
        value=display_value(row) if documented else "",
        review_status=row["review_status"],
        source_id=row["evidence_source_id"],
        source_title=row["title"] or row["file_name"] or "Fuente sin título",
        source_url=row["url"],
        page_number=row["page_number"],
        names_no_trim=NO_TRIM_NOTE in (row["extraction_note"] or ""),
    )


def _classify(rows: list[sqlite3.Row]) -> list[tuple[str, list[EvidenceClaim]]]:
    """Turn every live record about one field of one variant into evidence.

    Only a verified claim is a fact. A pending claim that contradicts another live
    claim is a dispute, and a pending claim on its own is reported as pending.
    """
    documented = [_claim(row) for row in rows if row["availability"] == "documented"]
    verified = [claim for claim in documented if claim.review_status == "verified"]
    pending = [claim for claim in documented if claim.review_status == "unreviewed"]
    values = {claim.value for claim in documented}
    result = [("fact", [claim]) for claim in verified]
    if len(values) > 1:
        result.append(("disputed", documented))
    elif pending and not verified:
        result.append(("pending", pending))
    if not documented:
        # Keeps the consulted source, so that the gap can be cited.
        result.append(("missing", [_claim(row) for row in rows]))
    return result


def retrieve(connection: sqlite3.Connection, question: str) -> Retrieval:
    catalog = load_catalog(connection)
    covered = {variant.model for variant in catalog}
    uncovered = [
        row["name"]
        for row in connection.execute("SELECT name FROM vehicle_model ORDER BY id")
        if row["name"] not in covered
    ]
    request = interpret(question, catalog, uncovered)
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

    # Trims of one model that share a value and source become one piece of evidence.
    models = {variant.id: variant.model for variant in catalog}
    groups: dict[tuple, tuple[str, str, list[EvidenceClaim], list[int]]] = {}
    for key in request.spec_keys:
        for variant_id in request.variant_ids:
            for kind, claims in _classify(records[key, variant_id]):
                signature = (key, kind, models[variant_id], *(c.model_dump_json() for c in claims))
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
