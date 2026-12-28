import { useState } from 'react'
import { decideMapping, type Mapping, type MappingChoice, type MappingStatus } from './api'
import type { Reviewer } from './ReviewerSignIn'

const STATUS: Record<MappingStatus, [label: string, className: string]> = {
  pending: ['Pending', 'unreviewed'],
  approved: ['Approved', 'verified'],
  rejected: ['Rejected', 'rejected'],
}
const STANCE = {
  supports: 'States this year',
  contradicts: '⚠ States another year',
  context: 'States no model year',
}

interface Props {
  mapping: Mapping
  reviewer: Reviewer | null
  onDecided: () => Promise<void>
}

export function MappingCard({ mapping, reviewer, onDecided }: Props) {
  const [reason, setReason] = useState('')
  const [evidenceUrl, setEvidenceUrl] = useState('')
  const [evidenceQuote, setEvidenceQuote] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  const name = `${mapping.model} ${mapping.model_year} ${mapping.trim}`
  const pending = mapping.status === 'pending'
  const importable = mapping.claims.filter((claim) => !claim.held_because)
  const { dependents } = mapping
  const lacksEvidence = mapping.needs_evidence && !(evidenceUrl.trim() && evidenceQuote.trim())

  async function decide(decision: MappingChoice) {
    if (!reviewer) return
    const question = {
      approved: `Approve ${name}? ${importable.length} values will be imported as pending. None will be verified.`,
      rejected: `Reject ${name}? Its values stay in quarantine.`,
      reversed:
        mapping.status === 'approved'
          ? `Reverse ${name}? Its ${dependents.pending} pending values leave the main database. Values that were decided before and reopened stay there, marked rejected in your name.`
          : `Reopen ${name}? It will be pending again.`,
    }[decision]
    if (!window.confirm(question)) return
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      const details = { reason: reason.trim() }
      const effect = await decideMapping(
        reviewer.token,
        mapping,
        decision,
        decision === 'approved'
          ? { ...details, evidenceUrl: evidenceUrl.trim(), evidenceQuote: evidenceQuote.trim() }
          : details,
      )
      setMessage(`Saved: ${effect}.`)
      setReason('')
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'The decision was not saved.')
    }
    await onDecided()
    setBusy(false)
  }

  return (
    <section className="mapping" aria-label={name}>
      <h4>
        {mapping.trim} → model year {mapping.model_year}{' '}
        <span className={`status ${STATUS[mapping.status][1]}`}>{STATUS[mapping.status][0]}</span>
      </h4>
      <p className="note">
        {[mapping.engine, mapping.transmission].filter(Boolean).join(' · ')} · Confidence{' '}
        {mapping.confidence}
      </p>
      {mapping.needs_evidence && pending && (
        <p className="flag">⚠ Nothing that could be read states this year.</p>
      )}
      <p>{mapping.rationale}</p>
      <strong>Not resolved</strong>
      <ul>
        {mapping.uncertainties.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
      <strong>Evidence</strong>
      <ul>
        {mapping.evidence.map((item) => (
          <li key={item.url}>
            <span className={item.stance === 'contradicts' ? 'flag' : undefined}>
              {item.access === 'refused' ? 'Not read' : STANCE[item.stance]}
            </span>
            :{' '}
            <a href={item.url} target="_blank" rel="noreferrer">
              {item.title}
            </a>{' '}
            ({item.publisher}
            {item.published && <>, published {item.published}</>})
            {item.quote && (
              <>
                {' '}
                <q>{item.quote}</q>
              </>
            )}
            {item.note && <p className="note">{item.note}</p>}
          </li>
        ))}
      </ul>
      <details>
        <summary>
          Values in this column ({mapping.claims.length})
        </summary>
        <div className="scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">Specification</th>
                <th scope="col">Value</th>
                <th scope="col">Printed</th>
                <th scope="col">Where</th>
                <th scope="col">Notes</th>
              </tr>
            </thead>
            <tbody>
              {mapping.claims.map((claim) => (
                <tr key={claim.spec_key}>
                  <th scope="row">{claim.label}</th>
                  <td>{claim.value}</td>
                  <td>
                    <q>{[claim.original_text, claim.original_unit].filter(Boolean).join(' ')}</q>
                  </td>
                  <td>
                    Page {claim.page_number}
                    <p className="note">{claim.source_locator}</p>
                  </td>
                  <td>
                    {claim.held_because && (
                      <p className="flag">Stays in quarantine: {claim.held_because}</p>
                    )}
                    {claim.note}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
      {mapping.status === 'approved' && (
        <p>
          Values from this mapping: {dependents.pending} pending, {dependents.verified} verified,{' '}
          {dependents.rejected} rejected.
          {dependents.verified > 0 && ' Reopen the verified ones before reversing it.'}
        </p>
      )}
      {mapping.history.length > 0 && (
        <details>
          <summary>History ({mapping.history.length})</summary>
          <ol>
            {mapping.history.map((entry, index) => (
              <li key={index}>
                {entry.decision} by {entry.reviewer}, {new Date(entry.decided_at).toLocaleString()}
                {entry.reason && <>: {entry.reason}</>}
                <p className="note">
                  {entry.effect}
                  {entry.reviewer_evidence && (
                    <>
                      {' · '}
                      <q>{entry.reviewer_evidence.quote}</q>, {entry.reviewer_evidence.url}
                    </>
                  )}
                </p>
              </li>
            ))}
          </ol>
        </details>
      )}
      {reviewer ? (
        <div className="mapping-form">
          {pending && (
            <fieldset>
              <legend>
                Evidence you read yourself {mapping.needs_evidence ? '(required to approve)' : '(optional)'}
              </legend>
              <p className="note">
                A page or document that states the model year of this car. Not a date of publication.
              </p>
              <label>
                Address{' '}
                <input
                  type="url"
                  value={evidenceUrl}
                  onChange={(event) => setEvidenceUrl(event.target.value)}
                />
              </label>{' '}
              <label>
                Exact words, with the year{' '}
                <input
                  maxLength={1000}
                  value={evidenceQuote}
                  onChange={(event) => setEvidenceQuote(event.target.value)}
                />
              </label>
            </fieldset>
          )}
          <label>
            Reason {pending ? '(optional)' : '(required)'}{' '}
            <input
              maxLength={1000}
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
          </label>{' '}
          {pending ? (
            <>
              <button
                aria-label={`Approve ${name}`}
                disabled={busy || lacksEvidence}
                onClick={() => void decide('approved')}
              >
                Approve mapping
              </button>{' '}
              <button
                aria-label={`Reject ${name}`}
                disabled={busy}
                onClick={() => void decide('rejected')}
              >
                Reject mapping
              </button>
            </>
          ) : (
            <button
              aria-label={`Reverse ${name}`}
              disabled={busy || !reason.trim() || dependents.verified > 0}
              onClick={() => void decide('reversed')}
            >
              Reverse decision
            </button>
          )}
        </div>
      ) : (
        <p className="note">Sign in to decide.</p>
      )}
      {message && <p role="status">{message}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  )
}
