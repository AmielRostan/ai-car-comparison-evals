"""Everything the assistant says that is not left to the model.

Comparisons, gaps, disputes and wrong premises are where a small model fails most,
so they are worded here, directly from the evidence.
"""

import re
from dataclasses import dataclass
from itertools import combinations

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


@dataclass(frozen=True)
class Note:
    text: str
    evidence: tuple[Evidence, ...] = ()
    warning: WarningKind | None = None


def _capital(text: str) -> str:
    return text[0].upper() + text[1:]


def _vehicles(retrieval: Retrieval, *items: Evidence) -> str:
    ids = [i for item in items for i in item.variant_ids]
    return vocab.describe_variants(retrieval.variants(ids))


def plain_facts(retrieval: Retrieval) -> list[Note]:
    """The facts without any model, used when its replies are refused."""
    return [
        Note(
            f"{_capital(i.label)}, {_vehicles(retrieval, i)}: "
            f"{'disponible' if i.spec_key == 'third_row' else i.claims[0].value}.",
            (i,),
        )
        for i in retrieval.of_kind("fact")
    ]


def _comparisons(retrieval: Retrieval) -> list[Note]:
    notes = []
    for key in retrieval.request.spec_keys:
        items = [i for i in retrieval.of_kind("fact") if i.spec_key == key]
        values = [tokens_of(item)[:1] for item in items]
        if not items or key == "torque_rpm" or any(not v or v[0].number is None for v in values):
            continue
        numbers = [v[0].number for v in values]
        label = items[0].label
        shown = [item.claims[0].value.split(" (")[0] for item in items]
        if len(set(numbers)) == 1:
            if len(items) > 1:
                text = f"{_capital(label)}: mismo valor, {shown[0]}, en {_vehicles(retrieval, *items)}."
                notes.append(Note(text, tuple(items)))
            continue
        if len(items) > 3:
            continue
        for a, b in combinations(range(len(items)), 2):
            high, low = (a, b) if numbers[a] > numbers[b] else (b, a)
            difference = round(numbers[high] - numbers[low], 6)
            if not difference:
                continue
            converted = any("kgfm" in items[i].claims[0].value for i in (a, b))
            if converted and difference <= KGFM_ROUNDING_NM:
                text = (
                    f"{_capital(label)}: prácticamente el mismo valor en "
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


def _disputes(retrieval: Retrieval) -> list[Note]:
    notes = []
    for item in retrieval.of_kind("disputed"):
        same_source = len({c.source_id for c in item.claims}) == 1
        claims = "; ".join(
            f"{c.value} ({'' if same_source else f'{c.source_title}, '}página {c.page_number}"
            + (", dato que no distingue versiones" if c.names_no_trim else "")
            + (", verificado" if c.review_status == "verified" else ", sin verificar")
            + ")"
            for c in item.claims
        )
        notes.append(
            Note(
                f"Hay una contradicción sin resolver sobre {vocab.the(item.label)} en "
                f"{_vehicles(retrieval, item)}: {'la misma ficha indica ' if same_source else ''}"
                f"{claims}. "
                "Los valores sin verificar no deben tomarse como confirmados.",
                (item,),
                "disputed",
            )
        )
    for item in retrieval.of_kind("pending"):
        notes.append(
            Note(
                f"Sobre {vocab.the(item.label)} en {_vehicles(retrieval, item)} hay un valor pendiente de "
                f"revisión humana ({item.claims[0].value}). No está confirmado.",
                (item,),
                "pending",
            )
        )
    return notes


def _gaps(retrieval: Retrieval) -> list[Note]:
    # Without a claim, no source was silent: a value existed and a person rejected it.
    groups: dict[tuple[bool, tuple[int, ...]], list[Evidence]] = {}
    for item in retrieval.of_kind("missing"):
        groups.setdefault((bool(item.claims), tuple(item.variant_ids)), []).append(item)
    return [
        Note(
            "La evidencia disponible en nuestro sistema "
            f"{'no informa' if silent else 'no tiene un valor confirmado para'} estos datos de "
            f"{_vehicles(retrieval, items[0])}: {vocab.join_words(i.label for i in items)}. "
            "Pueden existir en otras fuentes que todavía no incorporamos.",
            tuple(items),
            "missing",
        )
        for (silent, _), items in groups.items()
    ]


def _outside_the_evidence(retrieval: Retrieval) -> list[Note]:
    request = retrieval.request
    held = vocab.describe_variants(retrieval.catalog) if retrieval.catalog else "ningún vehículo"
    notes = [
        Note(
            f"No tenemos evidencia cargada sobre {name}. Solo hay datos de {held}.",
            warning="not_covered",
        )
        for name in request.not_covered
    ]
    if request.other_topics:
        notes.append(
            Note(
                f"No tenemos evidencia sobre {vocab.join_words(request.other_topics)}, "
                "así que no puedo responder esa parte.",
                warning="not_covered",
            )
        )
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


def system_notes(question: str, retrieval: Retrieval) -> list[Note]:
    notes = _premises(question, retrieval)
    if retrieval.request.compares:
        notes += _comparisons(retrieval)
    notes += _disputes(retrieval) + _gaps(retrieval)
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
