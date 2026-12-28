# Reviewing evidence

Extracted values are claims, not facts. A claim becomes usable as ground truth only after a person verifies it against the document.

## Get access

From `backend/`, with the virtual environment active:

```bash
python -m app.reviewers "Your name"
```

This prints an access token once. The name is recorded with every decision. Running the command again for the same name replaces the token. Anyone can read the evidence, but only a token holder can decide.

## Review a value

1. Open http://localhost:5173 and sign in with the token. It is forgotten when you close the tab.
2. Choose a **Model**, then an **Exact variant**. The variant shows year, trim, engine, gearbox and market, because models share trim names. A model marked "nothing to review" has no imported claims; look under **Source mappings**. Read "About this source" for caveats about the document.
3. Open **Source** or **Local copy** at the cited page. The local copy is checked against the hash of the imported file.
4. Compare the page with the printed text, the extracted value, the unit and the trim column.
5. Optionally write a reason, then choose **Verify** or **Reject**. Each click decides one value for one trim.

To change a decision, choose **Reopen** and decide again. Every step stays in the history.

- **Verified** means the document says this about this exact variant. It does not mean the document is right. The assistant can then state it, together with its condition if it has one ("Shown with: sin espejos"). It never shows the notes.
- **Rejected** means the claim should not be used, for example because it was misread or another claim is better supported.

For the Honda CR-V 2016 and the Chevrolet Captiva 2018, follow the [checklist](../data/reports/review_checklist.md).

## Verify several values at once

1. Open the page of the source and compare each value.
2. Tick the values you checked. There is no "select all".
3. Choose **Compare and verify selected**. The dialog shows value, printed text, unit, page and source side by side.
4. Confirm that you compared them, then verify.

A batch covers one exact variant. Each value gets its own record in the history. If one value is refused, none is saved. These values cannot be ticked and need their own decision: conflicts, two claims for one field, picture readings, values with a note, and values that were reopened.

## Decide on a source mapping

Most research sheets do not print their model year, so their values stay in quarantine. **Source mappings** proposes a year for each column of a sheet, with the evidence and what is not resolved.

1. Open the original source and the evidence. Look for words that state the model year. A date of publication is not a model year.
2. Choose **Approve mapping** or **Reject mapping**. Approving imports the values of that column as **pending**. It verifies nothing.
3. If nothing found so far states the year, you must give the address and the exact words of a page that does.

One column can have one year at a time.

To undo a decision, write a reason and choose **Reverse decision**. What happens to the values of an approved mapping:

| Value | On reversal |
| --- | --- |
| Verified | The reversal is refused. Reopen the value first. |
| Pending, never decided | Returns to quarantine. |
| Reopened after a decision | Stays, with its history, and is marked rejected in your name. |
| Rejected | Stays as it is. |

## Conflicts and picture readings

Choose "Conflicts and picture readings" under **Show** to see these first.

- **Conflict:** two claims give different values for one field. Only one can be verified, so decide which is better supported and reject the other. If neither is, leave both pending or reject both.
- **Read from a picture:** an AI assistant transcribed the figure. Compare every digit with the page.

## Missing fields

"Not given by the source" lists what the document does not say. These fields have no value and cannot be verified or rejected.

## What the server enforces

- The reviewer comes from the token and the time from the server. Neither can be sent by the client.
- A decision is refused if the record changed after the page was loaded.
- A second verified value for the same field and variant is refused, by the API and by the database.
- A batch names every claim and the version seen. Sending the same batch or mapping decision twice changes nothing.
- Importing and approving a mapping never verify anything.
- Mapping decisions keep the evidence as it was shown, who decided, when, why, and what changed.

## Known limits

- Tokens suit a local, single-machine app. They do not expire, and there is no command to remove a reviewer.
- Someone with direct access to the SQLite file can bypass the reviewer check, but not the database rules.
- The Markdown report shows decisions as of the last import. Run the import again to refresh it.
