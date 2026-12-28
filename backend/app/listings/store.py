"""Reads the stored adverts and says what is doubtful about each one.

Titles and places were written by strangers, so they are cleaned, and hidden if they look like
instructions. The notes of the research are internal: only fixed warnings derived from them leave.
"""

import re
import sqlite3
from collections.abc import Sequence
from datetime import date

from app.chat import vehicles
from app.chat.guardrails import is_suspicious
from app.chat.vocabulary import CatalogVariant, find_years
from app.schemas.listing import Listing
from app.wording import strip_invisible

STALE_DAYS = 30
SEDANS = {"honda-accord", "volkswagen-vento-gli", "volkswagen-passat"}

NO_MILEAGE = "No informa el kilometraje"
NO_TRIM = "No indica la versión"
NO_YEAR = "No informa el año"
NO_LINK = "Sin enlace utilizable al aviso"
OTHER_YEAR = "El título y la ficha del aviso dan años distintos"
HIDDEN_TITLE = "Título oculto: tenía texto inesperado"
DUPLICATE = "Posible duplicado de otro aviso"
# Facts that the research wrote down about an advert -> what a buyer has to know.
NOTED = {
    r"Copy of \S+, which could not be opened": (
        "Copia en otro sitio: no se pudo abrir el aviso original"
    ),
    r"remapped|modified engine|exhaust|lowering springs": "Menciona modificaciones mecánicas",
    r"does not say 4x2 or 4x4": "No dice si es 4x2 o 4x4",
    r"km, the data field": "El kilometraje no coincide dentro del mismo aviso",
    r"data error": "La versión anunciada no coincide con el catálogo",
    r"offers finance": "Ofrece financiación: confirmá que el precio sea el total",
}
_TRIM = re.compile(r"\bAdvertised trim: ([\w .\-/]{1,40}?)\.(?: |$)")
_URL = re.compile(r"https?://(?:www\.)?([^\s/<>\"'`|()\[\]]+)/[^\s<>\"'`|()\[\]]*")


def notice(observed: Sequence[str], reviewed: bool) -> str:
    days = sorted(set(observed))
    when = _day(days[0]) if len(days) == 1 else f"{_day(days[0])} y el {_day(days[-1])}"
    text = (
        f"Son precios pedidos en avisos observados {'el' if len(days) == 1 else 'entre el'} {when}. "
        "No son valuaciones ni ofertas vigentes: el auto puede haberse vendido o cambiado de precio."
    )
    return text if reviewed else f"{text} Los avisos todavía no tienen revisión humana."


def _day(iso: str) -> str:
    return f"{date.fromisoformat(iso[:10]):%d/%m/%Y}"


def _clean(text: str | None) -> str | None:
    """Text of a stranger on one line, or None if it looks like more than a description."""
    plain = " ".join(strip_invisible(text or "").replace("|", " ").split())
    return plain[:100] if plain and not is_suspicious(plain) else None


def read_listings(connection: sqlite3.Connection, today: date | None = None) -> list[Listing]:
    """Every advert that nobody rejected, the most recent observation of each address."""
    today = today or date.today()
    rows = connection.execute(
        """
        SELECT l.*, m.slug, m.make, m.name AS model, e.url, e.publisher, e.notes
        FROM market_listing l
        JOIN vehicle_model m ON m.id = l.vehicle_model_id
        JOIN evidence_source e ON e.id = l.evidence_source_id
        WHERE l.review_status <> 'rejected' AND e.review_status <> 'rejected'
        ORDER BY l.observed_at DESC, l.id
        """
    ).fetchall()
    known = [
        vehicles.not_covered(row["make"], row["name"])
        for row in connection.execute("SELECT make, name FROM vehicle_model ORDER BY id")
    ]
    listings: list[Listing] = []
    seen: set[str] = set()
    for row in rows:
        if row["url"] in seen or _names_another_model(row, known):
            continue
        if row["url"]:
            seen.add(row["url"])
        listing = _listing(row, known, today)
        original = next((o for o in listings if _same_car(o, listing)), None)
        if original:
            listing.duplicate_of = original.duplicate_of or original.id
            listing.warnings.append(DUPLICATE)
        listings.append(listing)
    return sorted(listings, key=lambda listing: listing.id)


def _names_another_model(row: sqlite3.Row, known: list[CatalogVariant]) -> bool:
    """An advert filed under a model that its own title contradicts proves nothing about it."""
    named = {m.model for m in vehicles.find_models(vehicles.canonical(row["advertised_title"]), known)}
    return bool(named) and row["model"] not in named


def _same_car(a: Listing, b: Listing) -> bool:
    """The same car advertised twice. Without a mileage there is not enough to tell."""
    if (a.model_slug, a.year, a.mileage_km) != (b.model_slug, b.year, b.mileage_km):
        return False
    same_price = (a.price, a.currency) == (b.price, b.currency)
    same_place = a.location is not None and a.location == b.location
    return bool(a.mileage_km) and (same_price or same_place)


def _listing(row: sqlite3.Row, known: list[CatalogVariant], today: date) -> Listing:
    notes = row["notes"] or ""
    trim = _TRIM.search(notes)
    title = _clean(row["advertised_title"])
    address = _URL.fullmatch(row["url"] or "")
    url = row["url"] if address else None
    days = max(0, (today - date.fromisoformat(row["observed_at"][:10])).days)
    years = {y for y, _ in find_years(vehicles.canonical(row["advertised_title"]), known)}
    checks = (
        (row["odometer_km"] is None, NO_MILEAGE),
        (trim is None, NO_TRIM),
        (row["advertised_year"] is None, NO_YEAR),
        (bool(years) and row["advertised_year"] not in (None, *years), OTHER_YEAR),
        (title is None, HIDDEN_TITLE),
        (url is None, NO_LINK),
        (days > STALE_DAYS, f"Observado hace {days} días: es probable que haya vencido"),
    )
    return Listing(
        id=row["id"],
        model_slug=row["slug"],
        make=row["make"],
        model=row["model"],
        body="sedan" if row["slug"] in SEDANS else "suv",
        title=title,
        year=row["advertised_year"],
        trim=trim[1] if trim else None,
        price=row["asking_price"],
        currency=row["currency"],
        mileage_km=row["odometer_km"],
        location=_clean(row["location"]),
        site=address[1] if address else "sitio no registrado",
        url=url,
        observed_at=row["observed_at"][:10],
        days_since_observed=days,
        confidence=row["confidence"],
        reviewed=row["review_status"] == "verified",
        warnings=[text for doubtful, text in checks if doubtful]
        + [text for pattern, text in NOTED.items() if re.search(pattern, notes)],
    )
