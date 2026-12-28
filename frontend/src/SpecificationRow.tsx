import { useState } from 'react'
import {
  sendDecision,
  type Decision,
  type ReviewStatus,
  type Source,
  type Specification,
} from './api'
import type { Reviewer } from './ReviewerSignIn'

const STATUS_LABELS: Record<ReviewStatus, string> = {
  unreviewed: 'Pending',
  verified: 'Verified',
  rejected: 'Rejected',
}

const formatTime = (iso: string) => new Date(iso).toLocaleString()

interface Props {
  specification: Specification
  source: Source | undefined
  reviewer: Reviewer | null
  onDecided: () => Promise<void>
  selected: boolean
  onSelect: (selected: boolean) => void
}

export function SpecificationRow({
  specification: spec,
  source,
  reviewer,
  onDecided,
  selected,
  onSelect,
}: Props) {
  const [reason, setReason] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const page = spec.page_number ? `#page=${spec.page_number}` : ''
  const fromImage = spec.extraction_method === 'image_transcription'
  const pending = spec.review_status === 'unreviewed'

  async function decide(decision: Decision) {
    if (!reviewer) return
    setBusy(true)
    setError(null)
    try {
      await sendDecision(reviewer.token, spec, decision, reason.trim())
      setReason('')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The decision was not saved.')
    }
    // Also after a refusal, so the row shows the current state.
    await onDecided()
    setBusy(false)
  }

  const name = `${spec.label}, ${spec.value}`
  return (
    <tr className={spec.conflicts.length > 0 ? 'conflict' : fromImage ? 'image' : undefined}>
      <td>
        {reviewer && pending && (
          <input
            type="checkbox"
            aria-label={`Select ${name}`}
            checked={selected}
            disabled={spec.individual_reasons.length > 0}
            onChange={(event) => onSelect(event.target.checked)}
          />
        )}
      </td>
      <th scope="row">
        {spec.label}
        {pending && spec.individual_reasons.length > 0 && (
          <p className="note">Decide on its own: {spec.individual_reasons.join(' ')}</p>
        )}
        {spec.conflicts.map((other) => (
          <p className="flag" key={other.specification_id}>
            ⚠ Conflict: page {other.page_number} gives {other.value} (
            {STATUS_LABELS[other.review_status].toLowerCase()})
          </p>
        ))}
        {spec.extraction_note && <p className="note">Internal note: {spec.extraction_note}</p>}
      </th>
      <td>
        {spec.value}
        {spec.condition && <p className="note">Shown with: {spec.condition}</p>}
      </td>
      <td>
        <q>{[spec.original_text, spec.original_unit].filter(Boolean).join(' ')}</q>
        <p className="note">{spec.source_excerpt}</p>
      </td>
      <td>
        Page {spec.page_number}
        <p className="note">{spec.source_locator}</p>
        {source?.url && (
          <a href={source.url + page} target="_blank" rel="noreferrer">
            Source
          </a>
        )}{' '}
        {source?.file_name && (
          <a href={`/api/v1/sources/${source.id}/file${page}`} target="_blank" rel="noreferrer">
            Local copy
          </a>
        )}
      </td>
      <td>{fromImage ? <span className="flag">⚠ Read from a picture</span> : 'PDF text'}</td>
      <td>
        <span className={`status ${spec.review_status}`}>{STATUS_LABELS[spec.review_status]}</span>
        {spec.reviewed_by && spec.reviewed_at && (
          <p className="note">
            {spec.reviewed_by}, {formatTime(spec.reviewed_at)}
            {spec.review_reason && <>: {spec.review_reason}</>}
          </p>
        )}
        {spec.history.length > 1 && (
          <details>
            <summary>History</summary>
            <ol>
              {spec.history.map((entry, index) => (
                <li key={index}>
                  {entry.decision} ({entry.value_seen}) by {entry.reviewer},{' '}
                  {formatTime(entry.decided_at)}
                  {entry.reason && <>: {entry.reason}</>}
                </li>
              ))}
            </ol>
          </details>
        )}
      </td>
      <td>
        {reviewer && (
          <div className="actions">
            <input
              aria-label={`Reason for ${name}`}
              placeholder="Reason (optional)"
              maxLength={1000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
            {pending ? (
              <>
                <button
                  aria-label={`Verify ${name}`}
                  disabled={busy}
                  onClick={() => void decide('verified')}
                >
                  Verify
                </button>
                <button
                  aria-label={`Reject ${name}`}
                  disabled={busy}
                  onClick={() => void decide('rejected')}
                >
                  Reject
                </button>
              </>
            ) : (
              <button
                aria-label={`Reopen ${name}`}
                disabled={busy}
                onClick={() => void decide('reopened')}
              >
                Reopen
              </button>
            )}
          </div>
        )}
        {error && <p role="alert">{error}</p>}
      </td>
    </tr>
  )
}
