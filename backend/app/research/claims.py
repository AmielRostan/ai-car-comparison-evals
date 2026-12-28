"""Read the research documents and store what they say as claims pending review.

The claims go to a database of their own, because many have no exact variant yet. Only
integrate.py copies those that do to the main database. See docs/market-research.md.
"""

import hashlib
import sqlite3
from collections import Counter
from dataclasses import replace
from pathlib import Path

from app.ingestion.documents import SPEC_KEYS, DocumentProfile
from app.ingestion.extract import (
    ExtractedDocument,
    ExtractedSpec,
    ExtractedVariant,
    ExtractionError,
    _check_headings,
    _join,
    _parse,
    read_row,
)
from app.ingestion.normalize import Value
from app.ingestion.pdf_text import PageText, read_pdf
from app.ingestion.store import save_document
from app.research.documents import ResearchDocument, Table, TickedRow
from app.research.manifest import Source

NO_VALUE = "No value for this field was found when the sheet was read for the research."
DRAWN_TICK = (
    "The value is a tick drawn as a shape, which cannot be parsed. An AI assistant saw it on "
    "the page. Check it."
)


def _visible_part(page: PageText, table: Table) -> PageText:
    """The page at the reader's scale, without the text beside or above this table."""
    chars = (
        replace(
            c,
            text=c.text.replace("ﬁ", "fi"),  # some sheets print it as one character
            x0=c.x0 * table.scale,
            x1=c.x1 * table.scale,
            top=c.top * table.scale,
        )
        for c in page.chars
    )
    return replace(page, chars=tuple(c for c in chars if c.x0 >= table.left))


def _read_ticked(page: PageText, table: Table, row: TickedRow) -> Value:
    labels = [c for c in page.chars if c.x_mid < table.column_edges[0]]
    printed = [
        _join([c for c in labels if abs(c.top - top) < 0.5])
        for top in {round(c.top, 1) for c in labels}
    ]
    if row.label not in printed:
        raise ExtractionError(f"row {row.label!r} not found")
    return Value(row.label, text=row.text)


def extract_document(path: Path, document: ResearchDocument) -> ExtractedDocument:
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != document.sha256:
        raise ExtractionError(f"{path.name} is not the file its profile was written for")
    pdf = read_pdf(path)
    found: list[dict[str, ExtractedSpec]] = [{} for _ in document.trims]
    for table in document.tables:
        page = _visible_part(pdf.pages[table.page - 1], table)
        _check_headings(table, page)
        page = replace(page, chars=tuple(c for c in page.chars if c.top >= table.top))
        for field in table.fields:
            cells = read_row(page, field.label, table.column_edges)
            for specs, trim, raw in zip(found, document.trims, cells, strict=True):
                specs[field.key] = ExtractedSpec(
                    key=field.key,
                    value=_parse(field, raw),
                    method="pdf_text",
                    page=table.page,
                    locator=f"row '{field.label}', column '{trim}'",
                    excerpt=f"{field.label}: {raw}",
                    note=document.notes.get(field.key),
                    condition=document.conditions.get(field.key),
                )
        for field in table.from_headings:
            for specs, heading in zip(found, table.headings, strict=True):
                printed = heading.split()[-1]
                specs[field.key] = ExtractedSpec(
                    key=field.key,
                    value=Value(printed, text=field.options[printed]),
                    method="pdf_text",
                    page=table.page,
                    locator=f"column heading '{heading}'",
                    excerpt=heading,
                    note=document.notes.get(field.key),
                )
        for row in table.ticked:
            value = _read_ticked(page, table, row)
            for specs, trim in zip(found, document.trims, strict=True):
                specs[row.key] = ExtractedSpec(
                    key=row.key,
                    value=value,
                    method="image_transcription",
                    page=table.page,
                    locator=f"row '{row.label}', column '{trim}'",
                    excerpt=row.label,
                    note=DRAWN_TICK,
                )
    return ExtractedDocument(
        _as_profile(document),
        tuple(
            _variant(document, trim, specs)
            for trim, specs in zip(document.trims, found, strict=True)
        ),
    )


def _variant(
    document: ResearchDocument, trim: str, specs: dict[str, ExtractedSpec]
) -> ExtractedVariant:
    engine = specs[document.engine_label_key].value
    power = specs["horsepower"].value
    gearbox = specs["transmission"].value
    name = " ".join(filter(None, (engine.original_text, engine.original_unit)))
    return ExtractedVariant(
        model_year=document.model_year,
        engine=f"{name}, {power.original_text} {power.original_unit}",
        # Where the cell only confirms the row label, the cell itself names no gearbox.
        transmission=gearbox.text if gearbox.original_text == "Si" else gearbox.original_text,
        trim=trim,
        specs=tuple(
            specs.get(key) or ExtractedSpec(key, None, note=document.notes.get(key, NO_VALUE))
            for key in SPEC_KEYS
        ),
    )


def _as_profile(document: ResearchDocument) -> DocumentProfile:
    """What the shared importer needs to know about the source."""
    return DocumentProfile(
        file_name=document.file_name,
        sha256=document.sha256,
        title=document.title,
        model_slug=document.model_slug,
        model_year=document.model_year,
        model_year_text="",
        table_page=document.tables[0].page,
        trims=document.trims,
        column_edges=document.tables[0].column_edges,
        fields=(),
        engine_label_key=document.engine_label_key,
        document_notes=(
            document.year_note,
            *document.document_notes,
            "The generation is not stated.",
            "This is a copy hosted by a third party, not by the manufacturer.",
        ),
    )


def save_claims(
    connection: sqlite3.Connection,
    document: ExtractedDocument,
    source: Source,
    *,
    captured_at: str,
    extracted_at: str,
) -> Counter[str]:
    """Always unreviewed: the shared importer has no way to store anything else."""
    return save_document(
        connection,
        document,
        source_url=source.url,
        captured_at=captured_at,
        extracted_at=extracted_at,
        publisher=source.publisher,
    )
