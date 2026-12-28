# Market research

How new vehicles are researched before they enter the comparison. The first round covers nine models. Its results are in [`data/reports/market_expansion.md`](../data/reports/market_expansion.md).

## Files

| File | What it is |
| --- | --- |
| `data/research/expansion_manifest.json` | Candidates, adverts, sources, conflicts and gaps. Written by hand, checked by code. |
| `data/research/mapping_proposals.json` | Proposed model years for sheets that print none. Written by hand, checked by code. |
| `data/raw/specifications/research/` | Local copies of the PDFs. Ignored by Git because they are copyrighted. |
| `data/local/research_claims.db` | Values read from those PDFs, all pending review. |
| `data/reports/market_expansion.md` | The report, generated from the two above. |
| `data/reports/source_reconciliation.md` | What the proposals rest on, and what is still open. |
| `data/reports/research_integration.md` | What entered the main database, and why the rest did not. |

## Commands

Run them from `backend/`. All of them can be repeated safely.

```
python -m app.research check            # validate the manifest, write nothing
python -m app.research import-listings  # adverts -> main database, unreviewed
python -m app.research import-claims    # PDF values -> research_claims.db, unreviewed
python -m app.research integrate        # claims with an exact variant -> main database, unreviewed
python -m app.research report           # write the Markdown report
```

The PDFs are not in the repository. To get one, download it from the address in the manifest and save it under the `file_name` given there. The importer checks its SHA-256 and skips files that are absent.

## Rules the code enforces

- An advert must be the page of one car, with a full asking price, in USD or ARS. Pages of results are refused, and so are titles that mention a down payment.
- Pesos stay in pesos. The manifest has no field for an exchange rate.
- What was seen but not verified is a *lead*. Leads are never imported.
- Only Argentine documents can be recorded as sources.
- "Inside the budget" must be backed by a USD advert in the manifest.
- Everything is stored as `unreviewed`. A row that a person has reviewed is never changed.

The code cannot tell whether an advert is honest, or whether a price in the text hides a down payment. A person has to read it.

## From research to review

`integrate` copies claims from `research_claims.db` to the main database, always as `unreviewed`. It can be repeated: unchanged rows are left alone, and so is every row a person has decided on. Use `--check` to count without writing.

A claim is copied only if all of this holds:

- The model year is certain: the sheet prints it (`year_printed` in `backend/app/research/documents.py`), or a person approved a source mapping for that column in the review.
- Model, year, engine, gearbox, trim and market are exactly those of one column of the sheet.
- The address and publisher match the manifest, and the local file has the expected SHA-256.
- Reading the file again gives exactly the same claim: value, printed text, page and place.
- No other variant has the same model, year and trim with a different engine or gearbox text.
- The field is not marked as `unclear`, and nobody rejected the claim in the research database.

The rest stays **quarantined** in `research_claims.db`. [`research_integration.md`](../data/reports/research_integration.md) lists each quarantined claim and why. Decisions made in the research database are not carried over: a value is verified in the main database or not at all.

To release a column whose year is assumed, decide on its mapping under **Evidence review > Source mappings**. See [reviewing evidence](review.md). Approving imports its claims at once, under the approved year, which may differ from the assumed one. `integrate` respects the same decisions.

To propose another year, add an entry to `mapping_proposals.json`. The code refuses a quote that does not contain the year, a quote from a page that was not read, and more than low confidence without a stated year. A date of publication goes in `published` and never counts as evidence.

Adverts stay unlinked. The import never links an advert to a variant, not even when the trim names match.

New rows in the main database change the evidence fingerprint of future evaluation runs. Earlier runs are not affected.
