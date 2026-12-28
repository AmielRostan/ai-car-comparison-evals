"""Store the adverts of the manifest as asking prices pending review. Safe to repeat."""

import sqlite3
from collections import Counter

from app.research.manifest import Listing, Manifest


def _notes(listing: Listing) -> str:
    advertised = (
        ("trim", listing.advertised_trim),
        ("engine", listing.advertised_engine),
        ("transmission", listing.advertised_transmission),
    )
    parts = [f"Advertised {name}: {value}." for name, value in advertised if value]
    if listing.republished_from:
        parts.append(f"Copy of {listing.republished_from}, which could not be opened.")
    parts.append("Asking price seen on the capture date; it may no longer be for sale.")
    return " ".join([*parts, *filter(None, (listing.note,))])


def _save_source(connection: sqlite3.Connection, listing: Listing) -> int:
    values = (listing.advertised_title, listing.site, listing.confidence, _notes(listing))
    key = (listing.url, listing.captured_at.isoformat())
    connection.execute(
        """
        INSERT INTO evidence_source (source_type, market_code, title, publisher, confidence,
                                     notes, url, captured_at)
        VALUES ('marketplace_listing', 'AR', ?, ?, ?, ?, ?, ?)
        ON CONFLICT (url, captured_at) DO UPDATE SET title = excluded.title,
            publisher = excluded.publisher, confidence = excluded.confidence,
            notes = excluded.notes
        WHERE review_status = 'unreviewed'
        """,
        (*values, *key),
    )
    row = connection.execute(
        "SELECT id FROM evidence_source WHERE url = ? AND captured_at = ?", key
    ).fetchone()
    return row["id"]


def _save_listing(connection: sqlite3.Connection, model_id: int, listing: Listing) -> str:
    source_id = _save_source(connection, listing)
    columns = {
        "vehicle_model_id": model_id,
        "advertised_title": listing.advertised_title,
        "advertised_year": listing.advertised_year,
        "asking_price": listing.asking_price,
        "currency": listing.currency,
        "odometer_km": listing.odometer_km,
        "location": listing.location,
        "observed_at": listing.captured_at.isoformat(),
        "confidence": listing.confidence,
    }
    existing = connection.execute(
        "SELECT * FROM market_listing WHERE evidence_source_id = ?", (source_id,)
    ).fetchone()
    if existing is None:
        row = {"evidence_source_id": source_id, **columns}
        connection.execute(
            f"INSERT INTO market_listing ({', '.join(row)})"
            f" VALUES ({', '.join('?' for _ in row)})",
            tuple(row.values()),
        )
        return "inserted"
    if all(existing[name] == value for name, value in columns.items()):
        return "unchanged"
    if existing["review_status"] != "unreviewed":
        return "kept_reviewed"
    connection.execute(
        f"UPDATE market_listing SET {', '.join(f'{name} = ?' for name in columns)} WHERE id = ?",
        (*columns.values(), existing["id"]),
    )
    return "updated"


def save_listings(connection: sqlite3.Connection, manifest: Manifest) -> Counter[str]:
    """Save every advert. The caller owns the transaction."""
    outcome: Counter[str] = Counter()
    for model in manifest.models:
        row = connection.execute(
            "SELECT id FROM vehicle_model WHERE slug = ?", (model.slug,)
        ).fetchone()
        if row is None:
            raise ValueError(f"{model.slug} is not a candidate model")
        for listing in model.listings:
            outcome[_save_listing(connection, row["id"], listing)] += 1
    return outcome
