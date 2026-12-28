"""What a question asks of the adverts: budget, currency, vehicles, years and mileage."""

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from app.chat import topics, vehicles
from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant
from app.ingestion.normalize import parse_number
from app.schemas.listing import Currency

Order = Literal["price", "mileage", "year"]

_NUMBER = r"\d{1,3}(?:[.,]\d{3})+(?!\d)|\d+(?:[.,]\d+)?"
_USD = r"usd|u\$s|us\$|u\$d|dolares"
_AMOUNT = re.compile(
    rf"(?<![\w$.,])(?:(?P<before>{_USD}|ars|\$)\s*)?(?P<number>{_NUMBER})"
    rf"(?:\s*(?P<times>millon(?:es)?|palos|mil|k)\b)?(?:\s*(?:de\s+)?(?P<after>{_USD}|ars|pesos)(?!\w))?"
    r"(?!\s*(?:de\s+)?(?:km|kilomet|cv\b|nm\b|mm\b|l\b|litros|cm|rpm|asientos|plazas|puertas|%)|[\w])"
)
_TIMES = {"millon": 1e6, "millones": 1e6, "palos": 1e6, "mil": 1e3, "k": 1e3}
_BUDGET_WORDS = re.compile(
    r"\b(?:tengo|presupuesto|gastar|hasta|maximo|menos de|invertir|cuento con|por|entre|de)\b"
    r"[^\d.;?!]{0,25}$"
)
_AT_LEAST = re.compile(r"\b(?:mas de|desde|minimo|como minimo|a partir de)\s*$")
_RATES = (
    re.compile(rf"\b(?:dolar|cotizacion|tipo de cambio)\b[^.;?!\d]{{0,30}}(?P<rate>{_NUMBER})"),
    re.compile(rf"\b1 (?:usd|dolar)\s*(?:=|son|a|es|equivale a)\s*(?:ars|\$)?\s*(?P<rate>{_NUMBER})"),
    re.compile(
        rf"(?:ars|\$)?\s*(?P<rate>{_NUMBER})\s*(?:pesos|ars)?\s*(?:por|/|cada|el)\s*(?:dolar\b|usd\b)"
    ),
)
PLAUSIBLE_RATE = (100, 20_000)
_MILEAGE = re.compile(
    rf"\b(?:menos de|hasta|maximo(?: de)?|no mas de|por debajo de)\s*(?P<number>{_NUMBER})"
    r"\s*(?P<times>mil|k)?\s*(?:km\b(?!/h)|kilometros)"
)
_ABOUT_LISTINGS = re.compile(
    r"\bavisos?\b|\banuncios?\b|\bpublicad[oa]s?\b|\bpublicacion(?:es)?\b|\busad[oa]s?\b|\bprecios?\b"
    r"|\bcuestan?\b|\bvalen?\b(?! (?:la|el|los) (?:potencia|torque|largo|ancho|alto|consumo|baul))|\bpresupuesto|\bcomprar|\bconviene|\brecomend|\bbarat[oa]s?\b"
    r"|\bkilometraje|\bkilometros recorridos|\ben venta\b"
)
_ADVICE_ALONE = re.compile(r"\bcomprar|\bconviene|\brecomend")
_ADVICE = re.compile(r"\bconviene|\brecomend|\bcomprar|\bbusco\b|\bopcion(?:es)?\b|\belegir")
_ORDERS: tuple[tuple[Order, str], ...] = (
    ("price", r"\bmas barat|\bmenor precio|\bmas economic|\bprecio mas bajo"),
    ("mileage", r"\bmenos (?:km|kilomet|rodad|uso)|\bmenor kilometraje"),
    ("year", r"\bmas nuev|\bmas reciente|\bmas modern|\bmenos anos"),
)
_FROM_YEAR = re.compile(
    r"\b(?:desde|a partir de|posterior(?:es)? a)(?: el| la| ano)*\s*(20\d\d)"
    r"|\b(20\d\d) (?:en adelante|o (?:mas nuev|posterior|superior))"
)
_YEARS = re.compile(r"\b(20\d\d)\s*(?:y|a|al|-)\s*(?:el )?(20\d\d)\b")
# Models often asked about that this project never researched. Without this list the answer
# would show other cars as if the question had been understood.
_ELSEWHERE = re.compile(
    r"\b(?:corolla|hilux|yaris|etios|sw4|cruze|onix|spin|equinox|trailblazer|ecosport|bronco|focus"
    r"|fiesta|ranger|ka|escape|hr-?v|city|civic|fit|golf|polo|nivus|t-?cross|virtus|gol|amarok|suran"
    r"|jeep|renegade|compass|commander|renault|duster|captur|koleos|sandero|stepway|peugeot|citroen"
    r"|fiat|nissan|kicks|x-?trail|hyundai|tucson|creta|santa fe (?:20\d\d|suv)|kia|sportage|seltos"
    r"|sorento|mitsubishi|outlander|subaru|forester|audi|bmw|mercedes|chery|tiggo|haval|baic|suzuki"
    r"|vitara|volvo|mazda)\b"
)


@dataclass(frozen=True)
class Range:
    low: float | None = None
    high: float | None = None


@dataclass(frozen=True)
class ListingRequest:
    budgets: dict[Currency, Range] = field(default_factory=dict)
    unclear_amount: bool = False  # a budget without a currency we can tell
    exchange_rate: float | None = None  # ARS for one USD, given in the question
    models: frozenset[str] = frozenset()
    makes: frozenset[str] = frozenset()
    trims: tuple[tuple[str, str], ...] = ()  # model and trim named with it
    body: Literal["suv", "sedan"] | None = None
    years: Range = Range()
    model_years: tuple[tuple[str, int], ...] = ()
    max_km: float | None = None
    order: Order | None = None
    wants_advice: bool = False
    elsewhere: bool = False  # names a car that was never researched
    only_advice: bool = False  # asks what to buy, without a word about adverts, prices or money


def _value(match: re.Match[str]) -> float:
    return parse_number(match["number"]) * _TIMES.get(match["times"] or "", 1)


def _exchange_rate(text: str) -> tuple[float | None, str]:
    """The rate the user states, and the text without it. None is ever assumed."""
    for pattern in _RATES:
        for match in pattern.finditer(text):
            rate = parse_number(match["rate"])
            if PLAUSIBLE_RATE[0] <= rate <= PLAUSIBLE_RATE[1]:
                return rate, text[: match.start()] + " ; " + text[match.end() :]
    return None, text


def _budgets(text: str) -> tuple[dict[Currency, Range], bool]:
    found: list[tuple[re.Match[str], float, Currency | None]] = []
    for match in _AMOUNT.finditer(text):
        value, sign = _value(match), match["before"] or match["after"]
        currency: Currency | None = None
        if sign and re.fullmatch(_USD, sign):
            currency = "USD"
        elif sign in ("ars", "pesos"):
            currency = "ARS"
        elif value >= 1_000_000:  # nobody means dollars; "$" and millions are pesos here
            currency = "ARS"
        found.append((match, value, currency))
    budgets: dict[Currency, Range] = {}
    unclear = False
    skip = False
    for n, (match, value, currency) in enumerate(found):
        if skip:
            skip = False
            continue
        if n + 1 < len(found):
            after, other, its_currency = found[n + 1]
            joined = re.fullmatch(r"\s*(?:y|a|-|hasta)\s*", text[match.end() : after.start()])
            shared = currency or its_currency
            if joined and shared and None in (currency, its_currency) or (
                joined and shared and currency == its_currency
            ):
                if value < 1000 and after["times"] and not match["times"]:
                    value *= _TIMES[after["times"]]  # "16 a 25 mil dólares"
                budgets[shared] = Range(min(value, other), max(value, other))
                skip = True
                continue
        if currency is None:
            meant = match["before"] or match["times"] or value >= 5000
            unclear |= bool(meant and value >= 1000 and _BUDGET_WORDS.search(text[: match.start()]))
        elif _AT_LEAST.search(text[: match.start()]):
            budgets[currency] = Range(value, None)
        else:
            budgets[currency] = Range(None, value)
    return budgets, unclear and not budgets


def interpret(question: str, known: Sequence[CatalogVariant]) -> ListingRequest | None:
    """None if the question is not about adverts, prices or buying."""
    text = topics.requested_text(vehicles.canonical(question))
    rate, rest = _exchange_rate(text)
    rest = _MILEAGE.sub(" ; ", rest)
    budgets, unclear = _budgets(rest)
    if not (_ABOUT_LISTINGS.search(text) or budgets):
        return None
    mentions = vehicles.find_mentions(text, (), known)
    models = frozenset(m.model for m in mentions if m.model)
    makes = {v.make for v in known if v.model in models}
    from_year, years = _FROM_YEAR.search(text), _YEARS.search(text)
    if years:
        span = Range(*sorted(float(y) for y in years.groups()))
    elif from_year:
        span = Range(float(from_year[1] or from_year[2]), None)
    else:
        span = Range()
    named_years = vocab.find_years(text, known) if span == Range() else []
    alone = [year for year, model in named_years if model is None]
    if alone:
        span = Range(min(alone), max(alone))
    mileage = _MILEAGE.search(text)
    return ListingRequest(
        budgets=budgets,
        unclear_amount=unclear,
        exchange_rate=rate,
        models=models,
        makes=frozenset(
            make
            for make in {v.make for v in known} - makes
            if re.search(rf"\b{'vw|volkswagen' if make == 'Volkswagen' else make.lower()}\b", text)
        ),
        trims=tuple((m.model, m.trim) for m in mentions if m.model and m.trim),
        body=(
            "suv" if re.search(r"\bsuvs?\b|\bcamionetas?\b", text)
            else "sedan" if re.search(r"\bsedan(?:es)?\b", text) else None
        ),
        years=span,
        model_years=tuple((model, year) for year, model in named_years if model),
        max_km=_value(mileage) if mileage else None,
        order=next((order for order, pattern in _ORDERS if re.search(pattern, text)), None),
        wants_advice=bool(_ADVICE.search(text)),
        elsewhere=bool(_ELSEWHERE.search(text)),
        only_advice=not budgets and not _ABOUT_LISTINGS.search(_ADVICE_ALONE.sub(" ", text)),
    )  # fmt: skip
