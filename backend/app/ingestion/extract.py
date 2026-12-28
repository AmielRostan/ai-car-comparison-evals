"""Read one supported PDF into exact variants with cited specifications."""

import hashlib
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

from app.ingestion.documents import NOT_STATED, SPEC_KEYS, DocumentProfile, ImageReading
from app.ingestion.normalize import Value
from app.ingestion.pdf_text import Char, PageText, read_pdf

ROW_TOLERANCE = 2.5  # points between a label and the values beside it
CELL_GAP = 6.0  # a wider horizontal gap starts a new cell
CENTRE_TOLERANCE = 4.0  # points between a value and the centre of its cell
EDGE_SLACK = 2.0  # long values may overflow their cell slightly


class ExtractionError(Exception):
    """The document is not what its profile describes. Nothing is imported."""


@dataclass(frozen=True)
class ExtractedSpec:
    key: str
    value: Value | None  # None = the document does not give it
    method: str | None = None  # 'pdf_text' | 'image_transcription'
    page: int | None = None
    locator: str | None = None
    excerpt: str | None = None
    note: str | None = None  # for the reviewer only
    condition: str | None = None  # printed by the source, a key of MEASUREMENT_CONDITIONS


@dataclass(frozen=True)
class ExtractedVariant:
    model_year: int
    engine: str
    transmission: str
    trim: str
    specs: tuple[ExtractedSpec, ...]  # exactly one per key in SPEC_KEYS
    conflicting: tuple[ExtractedSpec, ...] = ()  # contradicting claims from other pages


@dataclass(frozen=True)
class ExtractedDocument:
    profile: DocumentProfile
    variants: tuple[ExtractedVariant, ...]


def _join(chars: list[Char]) -> str:
    return " ".join("".join(c.text for c in sorted(chars, key=lambda c: c.x0)).split())


def assign_to_columns(centres: list[float], edges: tuple[float, ...]) -> list[int]:
    """Return, for every column, the index of the value that applies to it.

    Sheets merge cells when neighbouring trims share a value, and a merged value
    is centred on the columns it covers. Every column must be covered once.
    """
    columns = len(edges) - 1
    if columns == 1 and len(centres) == 1:
        return [0]  # nothing to tell apart, so alignment does not matter
    for cuts in combinations(range(1, columns), len(centres) - 1):
        bounds = (0, *cuts, columns)
        spans = list(zip(bounds, bounds[1:], strict=False))
        if all(
            abs(centre - (edges[start] + edges[stop]) / 2) <= CENTRE_TOLERANCE
            for centre, (start, stop) in zip(centres, spans, strict=True)
        ):
            return [i for i, (start, stop) in enumerate(spans) for _ in range(start, stop)]
    raise ExtractionError(f"values at x={centres} do not line up with the columns")


def read_row(page: PageText, label: str, edges: tuple[float, ...]) -> list[str]:
    """Find the row with this exact label and return its value for each column."""
    value_start = edges[0] - EDGE_SLACK
    label_chars = [c for c in page.chars if c.x_mid < value_start]
    tops: list[float] = []
    for top in sorted({c.top for c in label_chars}):
        if not tops or top - tops[-1] > ROW_TOLERANCE:
            tops.append(top)
    matches = [
        top
        for top in tops
        if _join([c for c in label_chars if 0 <= c.top - top <= ROW_TOLERANCE]) == label
    ]
    if len(matches) != 1:
        raise ExtractionError(f"expected one row labelled {label!r}, found {len(matches)}")

    chars = sorted(
        (
            c
            for c in page.chars
            if value_start <= c.x_mid <= edges[-1]
            and abs(c.top - matches[0]) <= ROW_TOLERANCE
            and c.text.strip()
        ),
        key=lambda c: c.x0,
    )
    if not chars:
        raise ExtractionError(f"row {label!r} has no values")
    # Whitespace was dropped to measure gaps, so rebuild each cell from its extent.
    extents: list[list[float]] = []
    for char in chars:
        if extents and char.x0 - extents[-1][1] <= CELL_GAP:
            extents[-1][1] = char.x1
        else:
            extents.append([char.x0, char.x1])
    cells = [
        _join(
            [
                c
                for c in page.chars
                if x0 <= c.x_mid <= x1 and abs(c.top - matches[0]) <= ROW_TOLERANCE
            ]
        )
        for x0, x1 in extents
    ]
    if len(cells) > len(edges) - 1:
        raise ExtractionError(f"row {label!r} has more values than columns: {cells}")
    owners = assign_to_columns([(x0 + x1) / 2 for x0, x1 in extents], edges)
    return [cells[i] for i in owners]


def _check_identity(profile: DocumentProfile, title: str, pages: tuple[PageText, ...]) -> None:
    visible = "".join(c.text for page in pages for c in page.chars)
    if profile.model_year_text not in visible and profile.model_year_text not in title:
        raise ExtractionError(f"{profile.model_year_text!r} not found in the document")


def _check_headings(profile: DocumentProfile, page: PageText) -> None:
    """Each trim heading must be printed inside the column assigned to it."""
    edges = profile.column_edges
    for trim, x0, x1 in zip(profile.trims, edges, edges[1:], strict=False):
        column = [c for c in page.chars if x0 <= c.x_mid <= x1]
        rows = {
            _join([c for c in column if abs(c.top - top) < 0.5]) for top in {c.top for c in column}
        }
        if trim not in rows:
            raise ExtractionError(f"heading {trim!r} not found in its column")


def _parse(field, raw: str) -> Value:
    try:
        return field.parse(raw)
    except (KeyError, ValueError) as error:
        raise ExtractionError(f"cannot read {field.key} from {raw!r}: {error}") from error


def _from_picture(
    profile: DocumentProfile, reading: ImageReading, extra_note: str | None = None
) -> ExtractedSpec:
    note = (
        "Transcribed by an AI assistant from a picture, not parsed. The label "
        "names no trim. Check it against the page."
    )
    return ExtractedSpec(
        key=reading.key,
        value=_parse(reading, reading.printed),
        method="image_transcription",
        page=profile.image_page,
        locator=f"energy label (picture), '{reading.label}'",
        excerpt=f"{reading.label}: {reading.printed}",
        note=" ".join(filter(None, (extra_note, note))),
    )


def extract(path: Path, profile: DocumentProfile) -> ExtractedDocument:
    content = path.read_bytes()
    if not content.startswith(b"%PDF-"):
        raise ExtractionError(f"{path.name} is not a PDF")
    if hashlib.sha256(content).hexdigest() != profile.sha256:
        raise ExtractionError(
            f"{path.name} is not the file this profile was written for. "
            "Review the new document and update app/ingestion/documents.py."
        )
    pdf = read_pdf(path)
    page = pdf.pages[profile.table_page - 1]
    _check_identity(profile, pdf.title, pdf.pages)
    _check_headings(profile, page)

    found: list[dict[str, ExtractedSpec]] = [{} for _ in profile.trims]
    for field in profile.fields:
        cells = read_row(page, field.label, profile.column_edges)
        for specs, trim, raw in zip(found, profile.trims, cells, strict=True):
            specs[field.key] = ExtractedSpec(
                key=field.key,
                value=_parse(field, raw),
                method="pdf_text",
                page=profile.table_page,
                locator=f"row '{field.label}', column '{trim}'",
                excerpt=f"{field.label}: {raw}",
                note=profile.notes.get(field.key),
            )
    for reading in profile.image_readings:
        for specs in found:
            specs[reading.key] = _from_picture(profile, reading)
    conflicting = tuple(
        _from_picture(profile, reading, profile.notes.get(reading.key))
        for reading in profile.conflicting_readings
    )

    variants = []
    for trim, specs in zip(profile.trims, found, strict=True):
        name = specs[profile.engine_label_key].value
        power = specs["horsepower"].value
        gearbox = specs["transmission"].value
        engine = " ".join(filter(None, (name.original_text, name.original_unit)))
        variants.append(
            ExtractedVariant(
                model_year=profile.model_year,
                engine=f"{engine}, {power.original_text} {power.original_unit}",
                transmission=gearbox.original_text,
                trim=trim,
                specs=tuple(
                    specs.get(key)
                    or ExtractedSpec(key, None, note=profile.notes.get(key, NOT_STATED))
                    for key in SPEC_KEYS
                ),
                conflicting=conflicting,
            )
        )
    return ExtractedDocument(profile, tuple(variants))
