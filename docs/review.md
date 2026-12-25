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
2. Choose a vehicle. Read "About this source" for caveats about the document.
3. Open **Source** or **Local copy** at the cited page. The local copy is checked against the hash of the imported file.
4. Compare the page with the printed text, the extracted value, the unit and the trim column.
5. Optionally write a reason, then choose **Verify** or **Reject**. Each click decides one value for one trim.

To change a decision, choose **Reopen** and decide again. Every step stays in the history.

- **Verified** means the document says this about this exact variant. It does not mean the document is right.
- **Rejected** means the claim should not be used, for example because it was misread or another claim is better supported.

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
- There is no bulk action, and importing never verifies anything.

## Known limits

- Tokens suit a local, single-machine app. They do not expire, and there is no command to remove a reviewer.
- Someone with direct access to the SQLite file can bypass the reviewer check, but not the database rules.
- The Markdown report shows decisions as of the last import. Run the import again to refresh it.
