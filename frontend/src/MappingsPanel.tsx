import type { Mapping, MappingOverview } from './api'
import { MappingCard } from './MappingCard'
import type { Reviewer } from './ReviewerSignIn'

interface Props {
  overview: MappingOverview
  reviewer: Reviewer | null
  onDecided: () => Promise<void>
}

/** Proposed model years, grouped by the sheet they are about. */
export function MappingsPanel({ overview, reviewer, onDecided }: Props) {
  const sheets = new Map<string, Mapping[]>()
  for (const mapping of overview.mappings) {
    const key = mapping.source.content_sha256
    sheets.set(key, [...(sheets.get(key) ?? []), mapping])
  }
  const held = new Map<string, string[]>()
  for (const claim of overview.quarantined) {
    const key = `${claim.model} ${claim.variant}: ${claim.reason}`
    held.set(key, [...(held.get(key) ?? []), `${claim.label} ${claim.value}`])
  }
  return (
    <>
      <p>
        These sheets do not print their model year. Decide which year each column describes. A date
        of publication is not a model year. Approving imports the values as <strong>pending</strong>
        ; you still have to verify each one.
      </p>
      {[...sheets.values()].map((mappings) => {
        const { source, model } = mappings[0]
        return (
          <article key={source.content_sha256} aria-label={`${model}, ${source.title}`}>
            <h3>{model}</h3>
            <p className="note">
              {source.title} · Publisher {source.publisher} · Published{' '}
              {source.published ?? 'unknown'}
              {source.published_basis && <> ({source.published_basis})</>} · Argentina:{' '}
              {source.market_basis} · SHA-256 {source.content_sha256.slice(0, 12)}…
            </p>
            <p>
              <a href={source.url} target="_blank" rel="noreferrer">
                Original source
              </a>{' '}
              {source.has_local_copy ? (
                <a
                  href={`/api/v1/mappings/${mappings[0].id}/file`}
                  target="_blank"
                  rel="noreferrer"
                >
                  Local copy
                </a>
              ) : (
                <span className="flag">No local copy, so nothing can be imported.</span>
              )}
            </p>
            {source.caveats.length > 0 && (
              <ul className="note">
                {source.caveats.map((caveat) => (
                  <li key={caveat}>{caveat}</li>
                ))}
              </ul>
            )}
            {mappings.map((mapping) => (
              <MappingCard
                key={mapping.id}
                mapping={mapping}
                reviewer={reviewer}
                onDecided={onDecided}
              />
            ))}
          </article>
        )
      })}
      <details>
        <summary>All quarantined values ({overview.quarantined.length})</summary>
        <ul>
          {[...held].map(([group, values]) => (
            <li key={group}>
              <strong>{group}</strong>
              <p className="note">{values.join('; ')}</p>
            </li>
          ))}
        </ul>
      </details>
    </>
  )
}
