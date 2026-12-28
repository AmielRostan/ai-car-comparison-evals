"""Finds the adverts a question asks for and words what they show, without any model.

Prices in different currencies are never put in one order unless the question gives the rate.
"""

import sqlite3
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date

from app.chat import vehicles
from app.chat import vocabulary as vocab
from app.chat.notes import Note
from app.chat.vocabulary import CatalogVariant, format_number, join_words
from app.listings.request import ListingRequest, Range, interpret
from app.listings.store import notice, read_listings
from app.schemas.listing import FoundListing, Listing, ListingResults

NEAR = 1.25  # adverts up to this much over the budget are shown apart
FIT_ORDER = {"within": 0, "listed": 0, "above": 1, "other_currency": 2}
CURRENCY_NAMES = {"USD": "dólares", "ARS": "pesos"}
UNKNOWNS = (
    "Lo que los avisos no prueban: estado mecánico, choques, mantenimiento, confiabilidad, "
    "equipamiento de seguridad, versión exacta ni que el auto siga a la venta."
)
NEXT_STEPS = (
    "Antes de decidir: abrí el aviso y confirmá precio y disponibilidad, verificá versión y año en "
    "el título, pedí el informe de dominio y hacé revisar el auto por un mecánico de tu confianza."
)


@dataclass(frozen=True)
class ListingSearch:
    request: ListingRequest
    results: ListingResults
    notes: list[Note]  # everything but the technical side, which needs the verified catalog

    @property
    def models(self) -> frozenset[str]:
        return frozenset(item.model for item in self.results.items)


def search(
    connection: sqlite3.Connection, question: str, today: date | None = None
) -> ListingSearch | None:
    """None if the question is not about adverts, or if there are none at all."""
    known = [
        vehicles.not_covered(row["make"], row["name"])
        for row in connection.execute("SELECT make, name FROM vehicle_model ORDER BY id")
    ]
    request = interpret(question, known)
    if request is None:
        return None
    stored = read_listings(connection, today)
    if not stored:
        return None
    unique = [listing for listing in stored if listing.duplicate_of is None]
    chosen, notes = _choose(unique, request)
    found, left_out = _against_budget(chosen, request)
    items = _sorted(found, request)
    if request.only_advice and not items:
        return None  # "¿conviene el Taos?" is not about adverts we do not have
    notes = [
        *_conclusions(items, request),
        *notes,
        *_budget_notes(items, left_out, request),
    ]
    hidden = len([x for x in stored if x.duplicate_of and _in_scope(x, request)])
    if hidden:
        notes.append(Note(f"Dejé afuera {_adverts(hidden)} que parece repetir otro aviso."))
    if items:
        notes.append(
            Note(
                notice([i.observed_at for i in items], all(i.reviewed for i in items)),
                warning="listing",
            )
        )
    return ListingSearch(
        request, ListingResults(items=items, exchange_rate=request.exchange_rate), notes
    )


# --- Which adverts


def _in(value: float | None, limits: Range) -> bool:
    if limits == Range():
        return True
    return value is not None and (limits.low or 0) <= value <= (limits.high or float("inf"))


def _in_scope(listing: Listing, request: ListingRequest) -> bool:
    """By vehicle only. A named model or make is never replaced by a similar one."""
    if request.elsewhere and not (request.models or request.makes):
        return False
    named = request.models or request.makes
    if named and not (listing.model in request.models or listing.make in request.makes):
        return False
    return request.body in (None, listing.body) or listing.model in request.models


def _choose(listings: list[Listing], request: ListingRequest) -> tuple[list[Listing], list[Note]]:
    notes = []
    if request.elsewhere:
        notes.append(
            Note(
                "La pregunta nombra un vehículo que no está entre los relevados. "
                f"Solo hay avisos de {join_words(dict.fromkeys(x.model for x in listings))}.",
                warning="not_covered",
            )
        )
    scope = [x for x in listings if _in_scope(x, request)]
    without = sorted(request.models - {x.model for x in scope})
    if without:
        notes.append(
            Note(f"No hay avisos recopilados de {join_words(without)}.", warning="not_covered")
        )
    chosen = []
    for model in dict.fromkeys(x.model for x in scope):
        own = [x for x in scope if x.model == model]
        years = {year for name, year in request.model_years if name == model}
        trims = [trim for name, trim in request.trims if name == model]
        exact = [x for x in own if _is_asked(x, years, trims)]
        if not exact:
            asked = " ".join([*trims[:1], *map(str, sorted(years))]).upper()
            notes.append(
                Note(
                    f"Ningún aviso de {model} dice ser {asked}. Muestro los otros avisos de "
                    f"{model}, que son de otra versión o año, o no lo aclaran.",
                    warning="not_covered",
                )
            )
        elif len(exact) < len(own):
            notes.append(
                Note(
                    f"No muestro {_adverts(len(own) - len(exact))} de {model} de otra versión o año, "
                    "o que no lo aclaran."
                )
            )
        chosen += exact or own
    dated = [x for x in chosen if _in(x.year, request.years)]
    if request.max_km is None:
        return dated, notes
    silent = [x for x in dated if x.mileage_km is None]
    if silent:
        notes.append(
            Note(
                f"No puedo saber si {_adverts(len(silent))} cumple el límite de kilometraje, porque "
                f"no lo informa: {join_words(dict.fromkeys(name(x) for x in silent))}."
            )
        )
    return [x for x in dated if x.mileage_km is not None and x.mileage_km <= request.max_km], notes


def _is_asked(listing: Listing, years: set[int], trims: list[str]) -> bool:
    if years and listing.year not in years:
        return False
    if not trims:
        return True
    advertised = CatalogVariant(1, listing.make, listing.model, 0, listing.trim or "")
    return any(vehicles.match_trim(trim, [advertised]) for trim in trims)


def _against_budget(
    listings: list[Listing], request: ListingRequest
) -> tuple[list[FoundListing], Counter[str]]:
    found, left_out = [], Counter()
    for listing in listings:
        rate, price_usd = request.exchange_rate, None
        price: float = listing.price
        limits = request.budgets.get(listing.currency)
        if rate and listing.currency == "ARS":
            price_usd = round(listing.price / rate)
        if limits is None and rate and request.budgets:
            # The other side of the rate that the user gave.
            [(currency, limits), *_] = request.budgets.items()
            price = listing.price / rate if currency == "USD" else listing.price * rate
        if not request.budgets:
            fit = "listed"
        elif limits is None:
            fit = "other_currency"
        elif _in(price, limits):
            fit = "within"
        elif limits.high and not limits.low and limits.high < price <= limits.high * NEAR:
            fit = "above"
        else:
            left_out[listing.currency] += 1
            continue
        found.append(FoundListing(**listing.model_dump(), fit=fit, price_usd=price_usd))
    return found, left_out


def _comparable(item: FoundListing, rate: float | None) -> tuple[str, float]:
    """Price with the currency it can be ordered in."""
    if rate:
        return "USD", item.price_usd if item.price_usd is not None else item.price
    return item.currency, item.price


def _sorted(items: list[FoundListing], request: ListingRequest) -> list[FoundListing]:
    def key(item: FoundListing) -> tuple:
        currency, price = _comparable(item, request.exchange_rate)
        by_price = (currency != "USD", price)
        first = {
            "mileage": (item.mileage_km is None, item.mileage_km or 0),
            "year": (-(item.year or 0),),
        }.get(request.order or "price", ())
        return (FIT_ORDER[item.fit], *first, *by_price, item.id)

    return sorted(items, key=key)


# --- What they show


def _adverts(count: int) -> str:
    return "1 aviso" if count == 1 else f"{count} avisos"


def name(item: Listing) -> str:
    """Model and year, and the trim in the words of the advert."""
    trim = item.trim if item.trim and not item.model.endswith(f" {item.trim}") else None
    words = [item.model, trim, str(item.year) if item.year else None]
    return " ".join(word for word in words if word)


def price_of(item: Listing) -> str:
    return f"{item.currency} {format_number(item.price)}"


def mileage_of(item: Listing) -> str:
    return "sin dato" if item.mileage_km is None else f"{format_number(item.mileage_km)} km"


def _full(item: FoundListing) -> str:
    return f"{name(item)}, {price_of(item)}, {mileage_of(item)}"


def _best(items: list[FoundListing], value: Callable[[FoundListing], float | None]):
    """Every advert that shares the lowest value, so that a tie is never hidden."""
    known = [(v, i) for i in items if (v := value(i)) is not None]
    lowest = min((v for v, _ in known), default=None)
    return [i for v, i in known if v == lowest]


def _leaders(items: list[FoundListing], rate: float | None) -> dict[str, list[FoundListing]]:
    return {
        "price": _best(items, lambda i: _comparable(i, rate)[1]),
        "year": _best(items, lambda i: -i.year if i.year else None),
        "mileage": _best(items, lambda i: i.mileage_km),
    }


def _summary(items: list[FoundListing], request: ListingRequest, scope: str) -> Note | None:
    if len(items) < 2:
        return None
    leaders = _leaders(items, request.exchange_rate)

    def listed(key: str, show: Callable[[FoundListing], str]) -> str:
        found = leaders[key]
        more = f" y {len(found) - 2} más" if len(found) > 2 else ""
        names = [f"{name(i)} ({show(i)})" for i in found[:2]]
        return (", ".join(names) if more else join_words(names)) + more

    def newest(item: FoundListing) -> str:
        return f"{price_of(item)}, {mileage_of(item)}"

    parts = [f"menor precio pedido, {listed('price', price_of)}"]
    if leaders["year"]:
        parts.append(f"más nuevo, {listed('year', newest)}")
    if leaders["mileage"]:
        parts.append(f"menor kilometraje informado, {listed('mileage', mileage_of)}")
    return Note(f"{scope}: {'; '.join(parts)}.")


def _conclusions(items: list[FoundListing], request: ListingRequest) -> list[Note]:
    fits = {fit: [i for i in items if i.fit == fit] for fit in FIT_ORDER}
    pool = fits["within"] or fits["listed"]
    notes = []
    if request.budgets:
        budget = join_words(_budget_text(c, r) for c, r in request.budgets.items())
        if not pool:
            comparable = "" if request.exchange_rate else " en esa moneda"
            text = f"Ningún aviso recopilado{comparable} entra en {budget}."
            if near := fits["above"]:
                text += f" Lo más cercano es {_full(near[0])}: está por encima."
            notes.append(Note(text))
        elif request.wants_advice:
            notes.append(_first_to_look_at(pool, request))
        else:
            verb = "entra" if len(pool) == 1 else "entran"
            notes.append(Note(f"{_adverts(len(pool))} {verb} en {budget}."))
    elif request.wants_advice and pool and len({i.currency for i in pool}) == 1:
        notes.append(_first_to_look_at(pool, request))
    if request.unclear_amount:
        notes.append(
            Note(
                "No pude saber si el presupuesto está en dólares o en pesos, así que no filtré por "
                "precio. Indicalo como USD o ARS.",
                warning="not_covered",
            )
        )
    for text, group in (
        ("Entre los que entran en tu presupuesto", fits["within"]),
        ("Entre los que lo superan por poco", fits["above"]),
        ("Entre los avisos", fits["listed"]),
        ("Entre los avisos que no pude comparar con tu presupuesto", fits["other_currency"]),
    ):
        currencies = ["USD"] if request.exchange_rate else ["USD", "ARS"]
        for currency in currencies:
            own = [i for i in group if _comparable(i, request.exchange_rate)[0] == currency]
            money = "" if request.exchange_rate else f", en {CURRENCY_NAMES[currency]}"
            if note := _summary(own, request, text + money):
                notes.append(note)
    if items:
        notes += [Note(UNKNOWNS)] + ([Note(NEXT_STEPS)] if request.wants_advice else [])
    return notes


def _first_to_look_at(pool: list[FoundListing], request: ListingRequest) -> Note:
    """What to look at first by what the adverts say. Not a judgment about the car."""
    leaders = _leaders(pool, request.exchange_rate)
    reasons = {"price": "menor precio pedido", "year": "más nuevo", "mileage": "menor kilometraje"}
    if len(pool) == 1:
        return Note(f"Un solo aviso entra en lo que pedís: {_full(pool[0])}.")
    if request.order and len(leaders[request.order]) == 1:
        [first] = leaders[request.order]
        why = [reasons[request.order]]
    else:
        score = Counter(i.id for found in leaders.values() for i in found)
        [(top, points), *rest] = score.most_common()
        if points < 2 or (rest and rest[0][1] == points):
            return Note(
                f"{_adverts(len(pool))} cumplen lo que pedís y ninguno gana en más de un criterio. "
                "Decime si priorizás precio, año o kilometraje."
            )
        first = next(i for i in pool if i.id == top)
        why = [
            reasons[key] + (", igual que otro aviso" if len(found) > 1 else "")
            for key, found in leaders.items()
            if first in found
        ]
    text = (
        f"Para mirar primero, solo por lo que dicen los avisos: {_full(first)} ({'; '.join(why)})."
    )
    if first.warnings:
        text += f" Atención: {'; '.join(w.lower() for w in first.warnings)}."
    return Note(text)


def _budget_text(currency: str, limits: Range) -> str:
    low, high = (None if v is None else f"{currency} {format_number(v)}" for v in (limits.low, limits.high))
    if low and high:
        return f"el rango de {low} a {high}"
    return f"un presupuesto de {high}" if high else f"un precio desde {low}"


def _budget_notes(
    items: list[FoundListing], left_out: Counter[str], request: ListingRequest
) -> list[Note]:
    notes = []
    if other := [i for i in items if i.fit == "other_currency"]:
        money = CURRENCY_NAMES[other[0].currency]
        notes.append(
            Note(
                f"{_adverts(len(other))} con precio en {money}: no sé si entran en tu presupuesto. "
                "No convierto monedas por mi cuenta; si me das una cotización, los comparo con esa.",
                warning="listing",
            )
        )
    if request.exchange_rate and any(i.price_usd is not None for i in items):
        notes.append(
            Note(
                "Los valores aproximados en dólares usan la cotización que indicaste: "
                f"1 USD = ARS {format_number(request.exchange_rate)}. No la verifiqué.",
                warning="listing",
            )
        )
    if total := sum(left_out.values()):
        notes.append(Note(f"No muestro {_adverts(total)} con precio fuera de ese rango."))
    if not items and not request.budgets and not (request.elsewhere or request.models):
        notes.append(Note("Ningún aviso recopilado cumple lo que pedís.", warning="not_covered"))
    return notes


# --- What the verified sheets add


def technical_note(
    found: ListingSearch, catalog: tuple[CatalogVariant, ...], verified: dict[int, set[str]]
) -> list[Note]:
    """Which of the models shown can also be compared by verified data, and with what limits."""
    items = found.results.items
    models = list(dict.fromkeys(i.model for i in items))
    covered = [v for v in catalog if v.model in models]
    notes = []
    if covered:
        shared = set.intersection(*(verified[v.id] for v in covered))
        fields = join_words(vocab.LABELS[k] for k in vocab.LABELS if k in shared) if shared else ""
        text = f"Con ficha técnica verificada: {vocab.describe_variants(covered)}."
        if fields:
            these = "De todas esas versiones" if len(covered) > 1 else "De esa versión"
            text += f" {these} puedo comparar: {fields}."
        for model in dict.fromkeys(v.model for v in covered):
            own = [i for i in items if i.model == model]
            sheets = [v for v in covered if v.model == model]
            same = [i for i in own if _same_name(i, sheets)]
            if not same:
                text += f" Ningún aviso de {model} coincide en año y versión con su ficha."
            elif len(same) < len(own):
                text += f" De {model}, solo {_adverts(len(same))} de {len(own)} dice ser esa versión y año."
        text += " Que coincida el nombre no confirma que el auto sea esa versión."
        notes.append(Note(text))
    bare = [m for m in models if m not in {v.model for v in covered}]
    if bare:
        notes.append(
            Note(
                f"Sin datos técnicos verificados: {join_words(bare)}. De esos modelos solo puedo "
                "comparar precio pedido, año y kilometraje según el aviso.",
                warning="not_covered",
            )
        )
    return notes


def _same_name(item: Listing, sheets: list[CatalogVariant]) -> bool:
    same_year = [replace(v) for v in sheets if v.model_year == item.year]
    return bool(item.trim and vehicles.match_trim(vocab.normalize(item.trim), same_year))


# --- As text


def as_markdown(results: ListingResults, limit: int = 8) -> list[str]:
    """The first adverts of each group, each with its link."""
    if not results.items:
        return []
    fits = {
        "within": "entra", "above": "supera por poco", "other_currency": "otra moneda", "listed": "–",
    }  # fmt: skip
    lines = [
        "| Aviso | Precio pedido | Kilometraje | Presupuesto | Observado | Fuente |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for fit in dict.fromkeys(i.fit for i in results.items):
        group = [i for i in results.items if i.fit == fit]
        for i in group[:limit]:
            price = price_of(i)
            if i.price_usd is not None:
                price += f" (≈ USD {format_number(i.price_usd)})"
            link = f"[{i.site}]({i.url})" if i.url else i.site
            lines.append(
                f"| {name(i)} | {price} | {mileage_of(i)} | {fits[fit]} | {i.observed_at} | {link} |"
            )
        if len(group) > limit:
            lines.append(f"| … y {_adverts(len(group) - limit)} más | | | {fits[fit]} | | |")
    return [*lines, ""]
