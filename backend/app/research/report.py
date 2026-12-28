"""The research as a readable document. Everything in it comes from the manifest or the sheets."""

import sqlite3
from collections import Counter

from app.ingestion.report import format_value
from app.research.manifest import Listing, Manifest, ModelResearch

EVIDENCE = {
    "documented": "manufacturer sheet",
    "press_only": "press only",
    "unresolved": "unresolved",
}
BUDGET = {
    "supported": "Yes, a full-price USD advert is inside the range",
    "above": "No, the USD adverts found are above it",
    "not_determined": "Not known: no usable USD advert",
}
CLAIMS = (
    ("horsepower", "Power"),
    ("torque", "Torque"),
    ("transmission", "Gearbox"),
    ("drivetrain", "Drive"),
    ("length", "Length"),
    ("luggage_capacity", "Boot"),
)


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _number(value: int) -> str:
    return f"{value:,}"


def _years(years: tuple[int, ...]) -> str:
    return str(years[0]) if len(years) == 1 else f"{min(years)}-{max(years)}"


def _price(listing: Listing) -> str:
    return f"{listing.currency} {_number(listing.asking_price)}"


def _bullets(title: str, items: tuple[str, ...]) -> list[str]:
    return [f"**{title}**", "", *(f"- {item}" for item in items), ""] if items else []


def _overview(manifest: Manifest) -> list[str]:
    lines = [
        "| Model | Recommended candidate | Evidence | Fits the budget? | Adverts |",
        "| --- | --- | --- | --- | --- |",
    ]
    for model in manifest.models:
        pick = next(c for c in model.candidates if c.recommended)
        lines.append(
            f"| {model.name} | {_years(pick.model_years)} {_cell(' / '.join(pick.trims))}, "
            f"{pick.engine}, {pick.transmission} | {EVIDENCE[pick.evidence]} | "
            f"{BUDGET[pick.budget]} | {len(model.listings)} |"
        )
    return lines


def _claims(connection: sqlite3.Connection, slug: str) -> list[str]:
    variants = connection.execute(
        """
        SELECT v.id, v.model_year, v.trim_name
        FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE m.slug = ? ORDER BY v.model_year, v.id
        """,
        (slug,),
    ).fetchall()
    if not variants:
        return []
    lines = [
        "**What the sheets say (extracted, nobody has reviewed it)**",
        "",
        f"| Version | {' | '.join(label for _, label in CLAIMS)} |",
        f"| --- |{' --- |' * len(CLAIMS)}",
    ]
    for variant in variants:
        found = {
            row["spec_key"]: format_value(row)
            for row in connection.execute(
                "SELECT * FROM technical_specification"
                " WHERE vehicle_variant_id = ? AND availability = 'documented'",
                (variant["id"],),
            )
        }
        cells = " | ".join(_cell(found.get(key, "not given")) for key, _ in CLAIMS)
        lines.append(f"| {variant['model_year']} {_cell(variant['trim_name'])} | {cells} |")
    return [*lines, ""]


def _model(model: ModelResearch, claims: sqlite3.Connection | None) -> list[str]:
    first, last = model.requested_years
    lines = [f"## {model.name}", "", model.summary, "", f"Requested years: {first}-{last}.", ""]
    if model.slug == "honda-accord":
        lines[4] = f"Requested years: {first} or later."
    lines += [
        "| Candidate | Years | Engine and gearbox | Evidence | Fits the budget? | Why |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for item in model.candidates:
        name = f"{' / '.join(item.trims)} (generation: {item.generation})"
        lines.append(
            f"| {'**Recommended:** ' if item.recommended else ''}{_cell(name)} | "
            f"{_years(item.model_years)} | {item.engine}; {item.transmission} | "
            f"{EVIDENCE[item.evidence]} | {BUDGET[item.budget]} | {_cell(item.reason)} |"
        )
    lines.append("")
    if model.listings:
        lines += [
            "**Asking prices seen**",
            "",
            "| Price | Year | Advert | Km | Place | Confidence | Note |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        lines += [
            f"| {_price(item)} | {item.advertised_year} | [{_cell(item.advertised_title)}]"
            f"({item.url}) | {'not given' if item.odometer_km is None else _number(item.odometer_km)}"
            f" | {_cell(item.location or 'not given')} | {item.confidence} | "
            f"{_cell(item.note or '')} |"
            for item in model.listings
        ]
        lines.append("")
    else:
        lines += ["**Asking prices seen:** none that could be opened.", ""]
    if claims is not None:
        lines += _claims(claims, model.slug)
    lines += ["**Technical sources**", ""]
    for source in model.sources:
        what = "manufacturer document" if source.kind == "manufacturer_document" else "press"
        lines.append(
            f"- [{source.title}]({source.url}) - {source.publisher}, {what}, "
            f"{source.published} ({source.published_basis}). Covers: {source.covers}."
            + (f" {source.note}" if source.note else "")
        )
        if source.file_name:
            lines.append(f"  Local copy `{source.file_name}`, SHA-256 `{source.sha256}`.")
    lines.append("")
    lines += _bullets("Conflicts", model.conflicts)
    lines += _bullets("Missing", model.gaps)
    lines += _bullets(
        "Leads, not verified and not stored",
        tuple(f"[{_short(i.url)}]({i.url}): {i.summary} {i.why_unverified}" for i in model.leads),
    )
    lines += _bullets(
        "Discarded", tuple(f"[{_short(i.url)}]({i.url}): {i.reason}" for i in model.rejected)
    )
    lines += _bullets("Next steps for a person", model.next_steps)
    return lines


def _short(url: str) -> str:
    host, _, path = url.split("://", 1)[1].partition("/")
    last = path.rstrip("/").rsplit("/", 1)[-1].split("itmId=")[-1].split("&")[0]
    return f"{host.removeprefix('www.')} {last}"


def build_report(manifest: Manifest, claims: sqlite3.Connection | None) -> str:
    listings = [listing for model in manifest.models for listing in model.listings]
    currencies = Counter(listing.currency for listing in listings)
    documents = sum(
        source.kind == "manufacturer_document" for m in manifest.models for source in m.sources
    )
    budget = manifest.budget
    lines = [
        "# Expansion research: nine candidate models",
        "",
        "Generated by `python -m app.research report` from "
        "`data/research/expansion_manifest.json`. Do not edit it by hand.",
        "",
        f"Researched on {manifest.researched_on}. Budget: about {budget.currency} "
        f"{_number(budget.target)}, flexible from {_number(budget.minimum)} to "
        f"{_number(budget.maximum)}. Argentine market only.",
        "",
        f"{len(listings)} adverts were opened and recorded ({currencies['USD']} in USD, "
        f"{currencies['ARS']} in ARS), and {documents} manufacturer documents were found. "
        "**Nothing here has been verified by a person.**",
        "",
        *_overview(manifest),
        "",
        "## How to read this",
        "",
        "- Prices are what sellers ask, seen on the research date. The cars may be gone, and sale "
        "prices are usually different.",
        "- Prices in pesos are kept in pesos. No exchange rate was assumed, so a peso price never "
        "counts as inside or outside the budget.",
        "- Adverts on rosariogarage.com are originals (medium confidence). Those on deautos.com "
        "are copies of adverts on other sites that could not be opened (low confidence).",
        "- 'Manufacturer sheet' means a document by the brand for Argentina was read. All of them "
        "are copies hosted by other sites.",
        "",
        "## Sources that could not be used",
        "",
        "| Site | Problem | Effect |",
        "| --- | --- | --- |",
        *(f"| {b.host} | {b.problem} | {b.effect} |" for b in manifest.blockers),
        "",
    ]
    for model in manifest.models:
        lines += _model(model, claims)
    if claims is None:
        lines += ["The values read from the sheets are not included: no claims database was found.", ""]
    return "\n".join(lines).rstrip() + "\n"
