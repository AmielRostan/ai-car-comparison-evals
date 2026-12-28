# Specification ingestion

`python -m app.ingestion` (run from `backend/`) reads the PDFs in `data/raw/specifications`, saves their specifications to SQLite and writes [the review report](../data/reports/specification_review.md). It uses no network, OCR or LLM.

| Module in `backend/app/ingestion` | Job |
| --- | --- |
| `pdf_text.py` | Extracts only the text visible on the page |
| `documents.py` | Describes each supported PDF: trims, columns, rows and caveats |
| `normalize.py` | Converts Argentine number formats and units |
| `extract.py` | Combines them into exact variants with citations |
| `store.py` | Saves without duplicates |
| `report.py` | Writes the review report |

## Rules

- **Files are pinned.** Each description applies to one SHA-256. A different file is refused, not guessed at.
- **All or nothing.** If a file is missing or does not match its description, nothing is imported.
- **Hidden text is ignored.** The Taos flyer contains older editions clipped or covered on the page. Ordinary extraction mixes them with the current values.
- **Merged cells are resolved by position.** A value that does not line up with the trim columns is an error.
- **Gaps are recorded as missing**, with a reason.
- **Nothing is verified automatically.** Repeating an import can update or replace pending records but never changes reviewed ones.

## Pictures

The Taos fuel consumption and fuel type appear only in a picture of the energy label. They were transcribed by an AI assistant from the rendered page, are listed as `ImageReading` in `documents.py`, and are stored with `extraction_method = 'image_transcription'`. Check these first.

## Source URLs

Addresses are in `data/raw/specifications/sources.json`. The PDFs do not record where they were downloaded, so each link was accepted only after downloading it on 2026-12-24 and finding the same SHA-256 as the local file:

| File | Host | Note |
| --- | --- | --- |
| `taos_2023.pdf` | `www.volkswagen.com.ar` | Volkswagen Argentina's own site |
| `tiguan_allspace_2018.pdf` | `www.megautos.com` | Press site. No copy on Volkswagen's own site was found |

This proves the content is the same, not that these were the original download addresses. If you change a link, run the import again. `captured_at` is the date the file was added to this repository folder.

## Contradictions inside a document

The Taos table (page 2) prints a displacement of 1.398 cm³ and its energy label (page 3) prints 1.395 cm³. Both are stored as separate claims for each trim. The label's figure is listed under `conflicting_readings` in `documents.py`. The importer does not choose between them; a person does. On 28 December 2026 1.395 was verified and 1.398 rejected for the three trims.

## Reviewing

See [Reviewing evidence](review.md).

## Known limits

- Only clipping, opaque rectangles and invisible text modes are detected as hiding text. Text hidden by a picture or an irregular shape would still be read.
- A new PDF needs its own description in `documents.py`.
