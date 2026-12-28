"""Which vehicles the assistant can talk about today, and questions it can really answer."""

import sqlite3
from collections import defaultdict

from app.chat.retrieval import load_catalog
from app.chat.vocabulary import DIMENSIONS, CatalogVariant, join_words
from app.listings.store import read_listings
from app.schemas.chat import Coverage, CoveredModel


def read_coverage(connection: sqlite3.Connection) -> Coverage:
    catalog = load_catalog(connection)
    trims: dict[tuple[str, int], list[str]] = {}
    for variant in catalog:
        trims.setdefault((variant.model, variant.model_year), []).append(variant.trim)
    verified = verified_fields(connection)
    listed = len([x for x in read_listings(connection) if x.duplicate_of is None])
    examples = _examples(catalog, verified)
    if listed:
        examples.insert(0, "Tengo USD 20.000 y busco una SUV usada. ¿Qué avisos hay?")
    return Coverage(
        listings=listed,
        vehicles=[CoveredModel(model=m, model_year=y, trims=t) for (m, y), t in trims.items()],
        examples=examples,
    )


def verified_fields(connection: sqlite3.Connection) -> dict[int, set[str]]:
    """The fields with a verified value, by variant."""
    verified: dict[int, set[str]] = defaultdict(set)
    for row in connection.execute(
        "SELECT vehicle_variant_id, spec_key FROM technical_specification"
        " WHERE review_status = 'verified' AND availability = 'documented'"
    ):
        verified[row["vehicle_variant_id"]].add(row["spec_key"])
    return verified


def _examples(catalog: tuple[CatalogVariant, ...], verified: dict[int, set[str]]) -> list[str]:
    """Each one is offered only if verified values answer it."""

    def having(*keys: str) -> list[CatalogVariant]:
        """One variant, the last one, of each model with a variant that has all the fields."""
        found = {
            v.model: v for v in catalog if set(keys) <= verified[v.id] and "[" not in v.trim
        }
        return list(found.values())

    examples = []
    power = having("horsepower", "torque")[-3:]
    if len(power) > 1:
        names = join_words(v.label for v in power)
        examples.append(f"Compará {names}: ¿cuál tiene más potencia y cuál más torque?")
    gearbox = having("transmission", "drivetrain")[:2]
    if len(gearbox) == 2:
        examples.append(f"Compará la caja y la tracción de {join_words(v.label for v in gearbox)}")
    if measured := having(*DIMENSIONS):
        examples.append(f"¿Qué dimensiones tiene {measured[0].label}?")
    if boot := having("luggage_capacity"):
        examples.append(f"¿Qué capacidad de baúl tiene {boot[-1].label}?")
    if not examples and (any_power := having("horsepower")):
        examples.append(f"¿Qué potencia tiene {any_power[0].label}?")
    return examples
