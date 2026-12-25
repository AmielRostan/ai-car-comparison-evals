import { useCallback, useEffect, useState } from 'react'
import { fetchReviewQueue, type ReviewQueue, type ReviewStatus, type Specification } from './api'
import { ReviewerSignIn, type Reviewer } from './ReviewerSignIn'
import { SpecificationRow } from './SpecificationRow'

type Filter = 'all' | 'attention' | ReviewStatus

const FILTERS: Record<Filter, string> = {
  all: 'All',
  attention: 'Conflicts and picture readings',
  unreviewed: 'Pending',
  verified: 'Verified',
  rejected: 'Rejected',
}

function matches(spec: Specification, filter: Filter): boolean {
  if (filter === 'all') return true
  if (filter === 'attention') {
    return spec.conflicts.length > 0 || spec.extraction_method === 'image_transcription'
  }
  return spec.review_status === filter
}

export function ReviewView() {
  const [queue, setQueue] = useState<ReviewQueue | null>(null)
  const [failed, setFailed] = useState(false)
  const [reviewer, setReviewer] = useState<Reviewer | null>(null)
  const [variantId, setVariantId] = useState<number | null>(null)
  const [filter, setFilter] = useState<Filter>('all')

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      setQueue(await fetchReviewQueue(signal))
      setFailed(false)
    } catch {
      if (!signal?.aborted) setFailed(true)
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    void load(controller.signal)
    return () => controller.abort()
  }, [load])

  const alert = failed && (
    <p role="alert">Could not load the evidence. Is the backend running on port 8000?</p>
  )
  if (!queue) return alert || <p>Loading evidence…</p>

  const count = (status: ReviewStatus) =>
    queue.specifications.filter((spec) => spec.review_status === status).length
  const variants = queue.variants.filter(({ id }) => variantId === null || id === variantId)

  return (
    <section>
      <h2>Evidence review</h2>
      {alert}
      <p>
        Compare each value with the cited page, then verify or reject it. Nothing is verified
        automatically. {count('unreviewed')} pending, {count('verified')} verified,{' '}
        {count('rejected')} rejected.
      </p>
      <ReviewerSignIn reviewer={reviewer} onChange={setReviewer} />
      {queue.variants.length === 0 && <p>No specifications have been imported yet.</p>}
      <div className="filters">
        <label>
          Vehicle{' '}
          <select
            value={variantId ?? ''}
            onChange={(event) => setVariantId(event.target.value ? Number(event.target.value) : null)}
          >
            <option value="">All vehicles</option>
            {queue.variants.map((variant) => (
              <option key={variant.id} value={variant.id}>
                {variant.model} {variant.model_year} {variant.trim}
              </option>
            ))}
          </select>
        </label>
        <label>
          Show{' '}
          <select value={filter} onChange={(event) => setFilter(event.target.value as Filter)}>
            {Object.entries(FILTERS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {variants.map((variant) => {
        const own = queue.specifications.filter((spec) => spec.variant_id === variant.id)
        const shown = own.filter((spec) => matches(spec, filter))
        const missing = queue.missing_fields.filter((field) => field.variant_id === variant.id)
        const caveats = queue.sources
          .filter(({ id }) => own.some((spec) => spec.source_id === id))
          .flatMap((source) => source.caveats)
        const heading = `${variant.model} ${variant.model_year} ${variant.trim}`
        return (
          <article key={variant.id} aria-label={heading}>
            <h3>{heading}</h3>
            <p className="note">
              {variant.engine} · {variant.transmission} · Market {variant.market_code} · Generation{' '}
              {variant.generation}
            </p>
            {caveats.length > 0 && (
              <details>
                <summary>About this source</summary>
                <ul>
                  {caveats.map((caveat) => (
                    <li key={caveat}>{caveat}</li>
                  ))}
                </ul>
              </details>
            )}
            {shown.length === 0 ? (
              <p>No values match this filter.</p>
            ) : (
              <div className="scroll">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">Specification</th>
                      <th scope="col">Extracted value</th>
                      <th scope="col">Printed text</th>
                      <th scope="col">Where</th>
                      <th scope="col">Method</th>
                      <th scope="col">Status</th>
                      <th scope="col">{reviewer ? 'Decision' : 'Sign in to decide'}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((spec) => (
                      <SpecificationRow
                        key={spec.id}
                        specification={spec}
                        source={queue.sources.find(({ id }) => id === spec.source_id)}
                        reviewer={reviewer}
                        onDecided={() => load()}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {missing.length > 0 && (
              <details>
                <summary>Not given by the source ({missing.length})</summary>
                <p className="note">
                  Unknown, not zero or “no”. There is nothing to verify until a source gives a value.
                </p>
                <ul>
                  {missing.map((field) => (
                    <li key={`${field.source_id}-${field.spec_key}`}>
                      <strong>{field.label}</strong>: {field.explanation}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </article>
        )
      })}
    </section>
  )
}
