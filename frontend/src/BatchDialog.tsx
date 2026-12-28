import { useEffect, useRef, useState } from 'react'
import { verifyBatch, type Source, type Specification, type Variant } from './api'
import type { Reviewer } from './ReviewerSignIn'

interface Props {
  variant: Variant
  claims: Specification[] // as they were on screen when the dialog opened
  sources: Source[]
  reviewer: Reviewer
  onClose: () => void
  onVerified: () => Promise<void>
}

/** The last look at the selected values of one variant, side by side with what is printed. */
export function BatchDialog({ variant, claims, sources, reviewer, onClose, onVerified }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  // One key per dialog: if the answer gets lost, sending again does not decide twice.
  const [key] = useState(() => crypto.randomUUID())
  const [checked, setChecked] = useState(false)
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => dialog.current?.showModal(), [])

  async function verify() {
    setBusy(true)
    setError(null)
    try {
      await verifyBatch(reviewer.token, key, claims, reason.trim())
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Nothing was verified.')
      setBusy(false)
      return
    }
    await onVerified()
  }

  return (
    <dialog ref={dialog} aria-labelledby="batch-title" onClose={onClose}>
      <h3 id="batch-title">
        Verify {claims.length} {claims.length === 1 ? 'value' : 'values'} of {variant.model}{' '}
        {variant.model_year} {variant.trim}
      </h3>
      <p className="note">
        {variant.engine} · {variant.transmission} · Market {variant.market_code}
      </p>
      <div className="scroll">
        <table>
          <thead>
            <tr>
              <th scope="col">Specification</th>
              <th scope="col">Value to verify</th>
              <th scope="col">Printed</th>
              <th scope="col">Printed unit</th>
              <th scope="col">Page</th>
              <th scope="col">Source</th>
            </tr>
          </thead>
          <tbody>
            {claims.map((claim) => {
              const source = sources.find(({ id }) => id === claim.source_id)
              const page = claim.page_number ? `#page=${claim.page_number}` : ''
              const converted =
                claim.unit && claim.original_unit && claim.unit !== claim.original_unit
              return (
                <tr key={claim.id}>
                  <th scope="row">{claim.label}</th>
                  <td>{claim.value}</td>
                  <td>
                    <q>{claim.original_text}</q>
                    <p className="note">{claim.source_locator}</p>
                  </td>
                  <td>
                    {claim.original_unit ?? 'none'}
                    {converted && (
                      <p className="flag">
                        {claim.original_unit} → {claim.unit}
                      </p>
                    )}
                  </td>
                  <td>
                    {source?.file_name ? (
                      <a
                        href={`/api/v1/sources/${source.id}/file${page}`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        Page {claim.page_number}
                      </a>
                    ) : (
                      `Page ${claim.page_number}`
                    )}
                  </td>
                  <td>
                    {source?.title}
                    <p className="note">
                      {source?.publisher ?? 'Unknown publisher'}
                      {source?.content_sha256 && (
                        <> · SHA-256 {source.content_sha256.slice(0, 12)}…</>
                      )}
                    </p>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p>
        <label>
          <input
            type="checkbox"
            checked={checked}
            onChange={(event) => setChecked(event.target.checked)}
          />{' '}
          I compared each of these values with its page, for this exact variant.
        </label>
      </p>
      <p>
        <label>
          Reason (optional){' '}
          <input
            maxLength={1000}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </label>
      </p>
      <p className="note">
        Recorded as {reviewer.name}, one decision per value. If one is refused, none is saved.
      </p>
      {error && <p role="alert">{error}</p>}
      <div className="actions tabs">
        <button disabled={!checked || busy} onClick={() => void verify()}>
          Verify {claims.length}
        </button>
        <button disabled={busy} onClick={onClose}>
          Cancel
        </button>
      </div>
    </dialog>
  )
}
