"""Markdown report for the person who checks imported specifications."""

import sqlite3

from app.ingestion.documents import SPEC_KEYS

STATUS_LABELS = {
    "unreviewed": "⏳ pending",
    "verified": "✅ verified",
    "rejected": "❌ rejected",
}
METHOD_LABELS = {"pdf_text": "PDF text", "image_transcription": "read from picture"}


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def markdown_table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [
        "| " + " | ".join(header) + " |",
        "|" + " --- |" * len(header),
        *("| " + " | ".join(map(_cell, row)) + " |" for row in rows),
        "",
    ]


def format_value(spec: sqlite3.Row) -> str:
    if spec["availability"] == "missing":
        return "missing"
    if spec["value_number"] is None:
        parts = [spec["value_text"], spec["unit"]]
    else:
        parts = [f"{spec['value_number']:g}", spec["unit"]]
    return " ".join(filter(None, parts))


def _original(spec: sqlite3.Row) -> str:
    return " ".join(filter(None, (spec["original_text"], spec["original_unit"])))


def _grouped(specs: list[tuple[str, sqlite3.Row]], describe) -> list[list[str]]:
    """One line per distinct content, naming the trims that share it."""
    groups: dict[tuple[str, ...], list[str]] = {}
    for trim, spec in specs:
        groups.setdefault(tuple(describe(spec)), []).append(trim)
    return [[key[0], ", ".join(trims), *key[1:]] for key, trims in groups.items()]


def _load(connection: sqlite3.Connection, source_id: int):
    variants = connection.execute(
        """
        SELECT v.*, m.make || ' ' || m.name AS model
        FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE v.id IN (SELECT vehicle_variant_id FROM technical_specification
                       WHERE evidence_source_id = ?)
        ORDER BY v.id
        """,
        (source_id,),
    ).fetchall()
    order = {key: i for i, key in enumerate(SPEC_KEYS)}
    specs = [
        (variant["trim_name"], spec)
        for variant in variants
        for spec in connection.execute(
            "SELECT * FROM technical_specification"
            " WHERE vehicle_variant_id = ? AND evidence_source_id = ?",
            (variant["id"], source_id),
        )
    ]
    specs.sort(key=lambda item: order.get(item[1]["spec_key"], len(order)))
    return variants, specs


def _comparison(sources: list) -> list[str]:
    header = ["Specification"]
    by_key: dict[str, list[str]] = {key: [] for key in SPEC_KEYS}
    for _, variants, specs in sources:
        for variant in variants:
            header.append(f"{variant['model']} {variant['model_year']} {variant['trim_name']}")
            for key, cells in by_key.items():
                claims = [
                    f"{format_value(s)} {STATUS_LABELS[s['review_status']].split()[0]}"
                    for _, s in specs
                    if s["vehicle_variant_id"] == variant["id"]
                    and s["spec_key"] == key
                    and s["availability"] == "documented"
                ]
                cells.append(" / ".join(claims) or "missing")
    return markdown_table(header, [[SPEC_KEYS[key], *cells] for key, cells in by_key.items()])


def build_report(connection: sqlite3.Connection) -> str:
    sources = [
        (source, *_load(connection, source["id"]))
        for source in connection.execute(
            "SELECT * FROM evidence_source WHERE file_name IS NOT NULL ORDER BY id"
        ).fetchall()
    ]
    everything = [spec for _, _, specs in sources for _, spec in specs]
    documented = [s for s in everything if s["availability"] == "documented"]
    counts = {
        status: sum(s["review_status"] == status for s in documented) for status in STATUS_LABELS
    }

    lines = [
        "# Specification review",
        "",
        "Generated from the database by `python -m app.ingestion`. Do not edit by hand.",
        "",
        "Imported values are **pending human review** (`review_status = 'unreviewed'`). "
        "The importer never marks anything as verified.",
        "",
        f"- Documented values: {len(documented)} ({counts['unreviewed']} pending, "
        f"{counts['verified']} verified, {counts['rejected']} rejected)",
        f"- Missing fields: {len(everything) - len(documented)}",
        "",
        "## Comparison",
        "",
        "⏳ pending human review · ✅ verified · ❌ rejected · *missing* = the document does "
        "not give it",
        "",
        *_comparison(sources),
    ]
    for source, variants, specs in sources:
        present = [item for item in specs if item[1]["availability"] == "documented"]
        absent = [item for item in specs if item[1]["availability"] == "missing"]
        lines += [
            f"## {source['file_name']}",
            "",
            f"- Title: {source['title']}",
            f"- Source URL: {source['url'] or '**not recorded**'}",
            f"- Captured: {source['captured_at']}",
            f"- SHA-256: `{source['content_sha256']}`",
            f"- Source review: {STATUS_LABELS[source['review_status']]}",
            "",
            "### Variants",
            "",
            *markdown_table(
                ["Model", "Year", "Engine", "Transmission", "Trim", "Market", "Status"],
                [
                    [
                        v["model"],
                        v["model_year"],
                        v["engine"],
                        v["transmission"],
                        v["trim_name"],
                        v["market_code"],
                        STATUS_LABELS[v["review_status"]],
                    ]
                    for v in variants
                ],
            ),
            "### Check first",
            "",
            *(f"- {note}" for note in (source["notes"] or "").splitlines()),
            "",
            *markdown_table(
                ["Field", "Trims", "Value", "Page", "Why"],
                _grouped(
                    [item for item in present if item[1]["extraction_note"]],
                    lambda s: (
                        SPEC_KEYS.get(s["spec_key"], s["spec_key"]),
                        format_value(s),
                        str(s["page_number"]),
                        s["extraction_note"],
                    ),
                ),
            ),
            "### Extracted values",
            "",
            *markdown_table(
                ["Field", "Trims", "Normalized", "Printed", "Page", "Excerpt", "Method", "Status"],
                _grouped(
                    present,
                    lambda s: (
                        SPEC_KEYS.get(s["spec_key"], s["spec_key"]),
                        format_value(s),
                        _original(s),
                        str(s["page_number"]),
                        s["source_excerpt"],
                        METHOD_LABELS[s["extraction_method"]],
                        STATUS_LABELS[s["review_status"]],
                    ),
                ),
            ),
            "### Missing fields",
            "",
            *markdown_table(
                ["Field", "Trims", "Reason"],
                _grouped(
                    absent,
                    lambda s: (
                        SPEC_KEYS.get(s["spec_key"], s["spec_key"]),
                        s["extraction_note"],
                    ),
                ),
            ),
        ]
    return "\n".join(lines).rstrip() + "\n"
