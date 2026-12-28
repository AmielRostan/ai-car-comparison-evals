"""Everything the assistant says that is not left to the model.

Comparisons, gaps, disputes and wrong premises are where a small model fails most,
so they are worded here, directly from the evidence. No unverified value is ever quoted.
"""

import re
from dataclasses import dataclass
from itertools import combinations

from app.chat import topics
from app.chat import vocabulary as vocab
from app.chat.checks import tokens_of
from app.chat.retrieval import Retrieval
from app.schemas.chat import Evidence, WarningKind

KGFM_ROUNDING_NM = 0.5  # sheets print kgfm with one decimal, which is about 0.5 Nm either way

UNIT_NAMES = {
    "L/100km": "L/100 km",
    "speeds": "velocidades",
    "cylinders": "cilindros",
    "seats": "asientos",
}


# The unit a value of each field would have in a question, for the fields that have one.
FIELD_UNITS = {
    **dict.fromkeys(vocab.DIMENSIONS, {"mm"}),
    **dict.fromkeys(vocab.CONSUMPTION, {"L/100km"}),
    "luggage_capacity": {"l"},
    "engine_displacement": {"cm³", "l"},
    "horsepower": {"CV"},
    "torque": {"Nm", "kgfm"},
    "torque_rpm": {"rpm"},
    "engine_cylinders": {"cylinders"},
    "transmission": {"speeds"},
    "acceleration_0_100": {"s"},
    "top_speed": {"km/h"},
    "seats": {"seats"},
}


@dataclass(frozen=True)
class Note:
    text: str
    evidence: tuple[Evidence, ...] = ()
    warning: WarningKind | None = None


def capital(text: str) -> str:
    return text[0].upper() + text[1:]


def _vehicles(retrieval: Retrieval, *items: Evidence) -> str:
    ids = [i for item in items for i in item.variant_ids]
    return vocab.describe_variants(retrieval.variants(ids))


def value_of(item: Evidence) -> str:
    return "disponible" if item.spec_key == "third_row" else item.claims[0].stated


def plain_facts(retrieval: Retrieval) -> list[Note]:
    """The facts without any model, used when its replies are refused."""
    return [
        Note(
            f"{capital(i.label)}, {_vehicles(retrieval, i)}: {value_of(i)}.",
            (i,),
        )
        for i in retrieval.of_kind("fact")
    ]


def not_comparable(retrieval: Retrieval, *items: Evidence) -> Note:
    """Two figures measured in different ways, or perhaps so, have no meaningful difference."""
    how = "; ".join(
        f"{_vehicles(retrieval, i)}: {i.claims[0].condition or 'sin condición registrada'}"
        for i in items
    )
    return Note(
        f"No se comparan los valores de {items[0].label}, porque no consta que se hayan medido "
        f"en las mismas condiciones ({how}).",
        items,
    )


def comparisons(retrieval: Retrieval, keys: tuple[str, ...] | None = None) -> list[Note]:
    """The difference between each two values. With `keys`, only of those fields."""
    notes = []
    for key in keys or retrieval.request.spec_keys:
        items = [i for i in retrieval.of_kind("fact") if i.spec_key == key]
        values = [tokens_of(item)[:1] for item in items]
        if not items or key == "torque_rpm" or any(not v or v[0].number is None for v in values):
            continue
        numbers = [v[0].number for v in values]
        conditions = [i.claims[0].condition for i in items]
        label = items[0].label
        if len(set(conditions)) == 1 and conditions[0]:
            label += f" ({conditions[0]})"
        shown = [item.claims[0].value.split(" (")[0] for item in items]
        if len(set(numbers)) == 1 and len(set(conditions)) == 1:
            if len(items) > 1:
                text = f"{capital(label)}: mismo valor, {shown[0]}, en {_vehicles(retrieval, *items)}."
                notes.append(Note(text, tuple(items)))
            continue
        if len(items) > 3 and not keys:
            continue
        for a, b in combinations(range(len(items)), 2):
            if conditions[a] != conditions[b]:
                notes.append(not_comparable(retrieval, items[a], items[b]))
                continue
            high, low = (a, b) if numbers[a] > numbers[b] else (b, a)
            difference = round(numbers[high] - numbers[low], 6)
            if not difference:
                continue
            converted = any("kgfm" in items[i].claims[0].value for i in (a, b))
            if converted and difference <= KGFM_ROUNDING_NM:
                text = (
                    f"{capital(label)}: prácticamente el mismo valor en "
                    f"{_vehicles(retrieval, items[a], items[b])}. La diferencia de "
                    f"{vocab.format_number(difference)} Nm se debe al redondeo de kgfm a Nm."
                )
                notes.append(Note(text, (items[a], items[b])))
                continue
            unit = shown[high].split(" ", 1)[1]
            text = (
                f"Diferencia de {label}: {vocab.format_number(difference)} {unit} "
                f"({shown[high]} en {_vehicles(retrieval, items[high])}; "
                f"{shown[low]} en {_vehicles(retrieval, items[low])})."
            )
            if key == "acceleration_0_100":
                text += " Un tiempo menor significa que acelera más rápido."
            notes.append(Note(text, (items[high], items[low])))
    return notes


def _may_be_about_an_unknown(token: vocab.Token, text: str, retrieval: Retrieval) -> bool:
    """A figure for something we do not know is not wrong: we cannot tell."""
    fits = [i for i in retrieval.evidence if token.unit in FIELD_UNITS.get(i.spec_key, ())]
    named = [i for i in fits if re.search(vocab.FIELD_PATTERNS[i.spec_key], text)]
    return any(item.kind != "fact" for item in named or fits)


def _premises(question: str, retrieval: Retrieval) -> list[Note]:
    """Values the user takes for granted that match none of the vehicles asked about."""
    text = vocab.normalize(question)
    facts = retrieval.of_kind("fact")
    notes = []
    for token in vocab.find_tokens(text):
        # "menos de 7 segundos" is a condition, not a claim.
        if token.unit is None or re.search(
            r"(?:\bmas|\bmenos|\bmayor|\bmenor|\bhasta|\bminimo|\bmaximo|\balrededor)(?: (?:de|a|que))?(?: los)?\s*$",
            text[: token.position],
        ):
            continue
        if _may_be_about_an_unknown(token, text, retrieval):
            continue
        related = [i for i in facts if any(t.unit == token.unit for t in tokens_of(i))]
        if related and not any(token.matches(t) for i in related for t in tokens_of(i)):
            # Our own name for the unit, never the user's text.
            value = f"{vocab.format_number(token.number)} {UNIT_NAMES.get(token.unit, token.unit)}"
            notes.append(
                Note(
                    f"El valor de {value} que menciona la pregunta no coincide con la "
                    f"evidencia verificada de {_vehicles(retrieval, *related)}.",
                    tuple(related),
                    "premise",
                )
            )
    return notes


def _by_vehicles(items: list[Evidence]) -> list[tuple[list[int], list[Evidence]]]:
    """Fields that lack a value in exactly the same vehicles are told together."""
    ids: dict[str, set[int]] = {}
    for item in items:
        ids.setdefault(item.spec_key, set()).update(item.variant_ids)
    groups: dict[tuple[int, ...], list[Evidence]] = {}
    for item in items:
        groups.setdefault(tuple(sorted(ids[item.spec_key])), []).append(item)
    return [(list(vehicles), found) for vehicles, found in groups.items()]


def _labels(items: list[Evidence]) -> str:
    return vocab.join_words(dict.fromkeys(i.label for i in items))


def _unconfirmed(retrieval: Retrieval) -> list[Note]:
    """Says which data nobody confirmed. The evidence has no values here, so none can be shown."""
    settled = {(i.spec_key, v) for i in retrieval.of_kind("fact") for v in i.variant_ids}
    notes = []
    for item in retrieval.of_kind("disputed"):
        subject = f"{vocab.the(item.label)} en {_vehicles(retrieval, item)}"
        if (item.spec_key, item.variant_ids[0]) in settled:
            text = (
                f"Hay una contradicción sin resolver sobre {subject}: además del valor verificado, "
                "hay otro sin verificar que no coincide. Ese otro valor no se informa."
            )
        else:
            text = (
                f"Hay una contradicción sin resolver sobre {subject}: la evidencia consultada da "
                "valores distintos y ninguno fue verificado. Por eso no se informa ninguno."
            )
        notes.append(Note(text, (item,), "disputed"))
    for ids, items in _by_vehicles(retrieval.of_kind("pending")):
        notes.append(
            Note(
                f"Todavía no hay un valor verificado para estos datos de "
                f"{vocab.describe_variants(retrieval.variants(ids))}: {_labels(items)}. "
                "Están pendientes de revisión humana, así que por ahora son desconocidos. "
                "Eso no significa que el vehículo no los tenga.",
                tuple(items),
                "pending",
            )
        )
    return notes


def _gaps(retrieval: Retrieval) -> list[Note]:
    # Without a claim, no source was silent: a value existed and a person rejected it.
    missing = retrieval.of_kind("missing")
    return [
        Note(
            "La evidencia disponible en nuestro sistema "
            f"{'no informa' if silent else 'no tiene un valor confirmado para'} estos datos de "
            f"{vocab.describe_variants(retrieval.variants(ids))}: {_labels(items)}. "
            "Pueden existir en otras fuentes que todavía no incorporamos.",
            tuple(items),
            "missing",
        )
        for silent in (True, False)
        for ids, items in _by_vehicles([i for i in missing if bool(i.claims) == silent])
    ]


def _gaps_in_table(retrieval: Retrieval) -> list[Note]:
    """The same in two notes at most, because the table already shows each empty cell."""
    missing = retrieval.of_kind("missing")
    asked = set(retrieval.request.variant_ids)
    nobody, some = [], []
    for ids, items in _by_vehicles(missing):
        (nobody if set(ids) == asked else some).append((ids, items))
    notes = []
    if nobody:
        items = [i for _, found in nobody for i in found]
        text = (
            f"Sin comparación posible: {_labels(items)}. La evidencia disponible en nuestro sistema "
            "no tiene un dato verificado de ninguno de los vehículos consultados."
        )
        notes.append(Note(text, tuple(items), "missing"))
    if some:
        listed = "; ".join(
            f"{_labels(items)}, en {vocab.describe_variants(retrieval.variants(ids))}"
            for ids, items in some
        )
        text = (
            f"La evidencia disponible en nuestro sistema no tiene un dato verificado de: {listed}. "
            "Puede existir en otras fuentes que todavía no incorporamos."
        )
        notes.append(Note(text, tuple(i for _, found in some for i in found), "missing"))
    return notes


def _outside_the_evidence(retrieval: Retrieval) -> list[Note]:
    request = retrieval.request
    held = vocab.describe_variants(retrieval.catalog) if retrieval.catalog else "ningún vehículo"
    notes = [
        Note(
            f"No tenemos evidencia verificada sobre {name}. Solo hay datos de {held}.",
            warning="not_covered",
        )
        for name in request.not_covered
    ]
    if request.trims_alone and not request.with_listings:
        notes.append(
            Note(
                f"{vocab.join_words(request.trims_alone)}: es un nombre de versión que pueden usar "
                f"varios modelos. Indicá también el modelo. Hay datos de {held}.",
                warning="not_covered",
            )
        )
    if topics.EQUIPMENT in request.subjects:
        related = [
            i for i in retrieval.of_kind("fact") if i.spec_key in topics.SUBJECTS[topics.EQUIPMENT][1]
        ]
        text = (
            "No tenemos evidencia verificada sobre el equipamiento de confort, multimedia y "
            "asistencias, así que no puedo responder ni comparar esa parte."
        )
        if related:
            text += f" Lo único relacionado que está verificado es: {_labels(related)}."
        notes.append(Note(text, warning="not_covered"))
    if request.unknown_item:
        notes.append(
            Note(
                "La pregunta también pide algo que no reconocí como dato técnico, así que esa parte "
                f"queda sin responder. Puedo responder sobre: {vocab.join_words(vocab.LABELS.values())}.",
                warning="not_covered",
            )
        )
    if request.other_topics:
        notes.append(
            Note(
                f"No tenemos evidencia sobre {vocab.join_words(request.other_topics)}, "
                "así que no puedo responder esa parte.",
                warning="not_covered",
            )
        )
    if request.with_listings:
        return notes
    if not notes and not request.variant_ids:
        notes.append(
            Note(
                f"No reconocí un vehículo ni un dato técnico en la pregunta. Hay datos de {held}. "
                "Probá con una versión y un dato, por ejemplo potencia, caja o baúl.",
                warning="not_covered",
            )
        )
    elif not notes and not request.spec_keys:
        notes.append(
            Note(
                "No reconocí qué dato técnico te interesa. Puedo responder sobre: "
                f"{vocab.join_words(vocab.LABELS.values())}.",
                warning="not_covered",
            )
        )
    return notes


def system_notes(
    question: str, retrieval: Retrieval, conclusions: list[Note] | None = None
) -> list[Note]:
    """`conclusions` takes the place of the differences between each two vehicles."""
    notes = _premises(question, retrieval)
    if conclusions is not None:
        notes += conclusions
    elif retrieval.request.compares:
        notes += comparisons(retrieval)
    notes += _unconfirmed(retrieval)
    notes += _gaps(retrieval) if conclusions is None else _gaps_in_table(retrieval)
    unscoped = [i for i in retrieval.of_kind("fact") if i.claims[0].names_no_trim]
    if unscoped:
        models = vocab.join_words(
            dict.fromkeys(
                f"{v.model} {v.model_year}"
                for i in unscoped
                for v in retrieval.variants(i.variant_ids)
            )
        )
        notes.append(
            Note(
                f"La fuente de estos datos no distingue versiones: "
                f"{vocab.join_words(dict.fromkeys(i.label for i in unscoped))}. "
                f"Corresponden al modelo {models} y no están confirmados para una versión en "
                "particular.",
                tuple(unscoped),
                "no_trim",
            )
        )
    return notes + _outside_the_evidence(retrieval)
