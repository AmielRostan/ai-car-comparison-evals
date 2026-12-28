import { useCallback, useEffect, useState } from 'react'
import {
  fetchMappings,
  fetchReviewQueue,
  type MappingOverview,
  type ReviewQueue,
  type ReviewStatus,
  type Specification,
  type Variant,
} from './api'
import { BatchDialog } from './BatchDialog'
import { EvidenceCounts } from './EvidenceCounts'
import { MappingsPanel } from './MappingsPanel'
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

// Two variants may share a trim name, or even year and trim, so the choice shows everything.
export const exactName = (variant: Variant) =>
  [
    `${variant.model_year} ${variant.trim}`,
    variant.engine,
    variant.transmission,
    `Market ${variant.market_code}`,
  ].join(' · ')

// By version: a tick belongs to the claim as it was seen, and ids can be used again.
const tick = (spec: Specification) => `${spec.id}:${spec.version}`

function matches(spec: Specification, filter: Filter): boolean {
  if (filter === 'all') return true
  if (filter === 'attention') {
    return spec.conflicts.length > 0 || spec.extraction_method === 'image_transcription'
  }
  return spec.review_status === filter
}

export function ReviewView() {
  const [queue, setQueue] = useState<ReviewQueue | null>(null)
  const [mappings, setMappings] = useState<MappingOverview | null>(null)
  const [mappingsFailed, setMappingsFailed] = useState(false)
  const [tab, setTab] = useState<'values' | 'mappings'>('values')
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [batch, setBatch] = useState<Specification[] | null>(null)
  const [failed, setFailed] = useState(false)
  const [reviewer, setReviewer] = useState<Reviewer | null>(null)
  const [modelSlug, setModelSlug] = useState('')
  const [variantId, setVariantId] = useState<number | null>(null)
  const [filter, setFilter] = useState<Filter>('all')

  const load = useCallback(async (signal?: AbortSignal) => {
    // Apart, so that a problem with the research files does not stop the review of values.
    const values = fetchReviewQueue(signal).then(
      (loaded) => {
        setQueue(loaded)
        setFailed(false)
      },
      () => {
        if (!signal?.aborted) setFailed(true)
      },
    )
    const proposals = fetchMappings(signal).then(
      (loaded) => {
        setMappings(loaded)
        setMappingsFailed(false)
      },
      () => {
        if (!signal?.aborted) setMappingsFailed(true)
      },
    )
    await Promise.all([values, proposals])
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
  const ofModel = queue.variants.filter((v) => !modelSlug || v.model_slug === modelSlug)
  const variants = ofModel.filter(({ id }) => variantId === null || id === variantId)
  const pendingOf = (slug: string) =>
    queue.specifications.filter(
      (spec) =>
        spec.review_status === 'unreviewed' &&
        queue.variants.some((v) => v.id === spec.variant_id && v.model_slug === slug),
    ).length
  const modelNote = (slug: string) =>
    queue.variants.some((v) => v.model_slug === slug)
      ? `${pendingOf(slug)} pending`
      : 'nothing to review'

  const openMappings = mappings?.mappings.filter(({ status }) => status === 'pending').length

  function select(id: string, on: boolean) {
    setSelected((before) => {
      const after = new Set(before)
      if (on) after.add(id)
      else after.delete(id)
      return after
    })
  }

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
      {mappings && <EvidenceCounts overview={mappings} />}
      {mappingsFailed && <p role="alert">Could not load the source mappings.</p>}
      <div className="actions tabs" role="group" aria-label="What to review">
        <button aria-pressed={tab === 'values'} onClick={() => setTab('values')}>
          Values
        </button>
        <button aria-pressed={tab === 'mappings'} onClick={() => setTab('mappings')}>
          Source mappings{openMappings !== undefined && ` (${openMappings} pending)`}
        </button>
      </div>
      {tab === 'mappings' ? (
        mappings && (
          <MappingsPanel overview={mappings} reviewer={reviewer} onDecided={() => load()} />
        )
      ) : (
        <>
          {queue.variants.length === 0 && <p>No specifications have been imported yet.</p>}
          <div className="filters">
            <label>
              Model{' '}
              <select
                value={modelSlug}
                onChange={(event) => {
                  setModelSlug(event.target.value)
                  setVariantId(null) // a variant belongs to one model
                }}
              >
                <option value="">All models</option>
                {queue.models.map(({ slug, name }) => (
                  <option key={slug} value={slug}>
                    {name} ({modelNote(slug)})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Exact variant{' '}
              <select
                value={variantId ?? ''}
                disabled={ofModel.length === 0}
                onChange={(event) => setVariantId(event.target.value ? Number(event.target.value) : null)}
              >
                <option value="">All variants</option>
                {ofModel.map((variant) => (
                  <option key={variant.id} value={variant.id}>
                    {modelSlug ? '' : `${variant.model} `}
                    {exactName(variant)}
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
          {modelSlug && ofModel.length === 0 && (
            <p>
              There is nothing to review for this model yet: no value has an exact variant and a usable
              source. Look under <strong>Source mappings</strong>. The reasons are also in{' '}
              <code>data/reports/research_integration.md</code>.
            </p>
          )}
          {variants.map((variant) => {
            const own = queue.specifications.filter((spec) => spec.variant_id === variant.id)
            const shown = own.filter((spec) => matches(spec, filter))
            const missing = queue.missing_fields.filter((field) => field.variant_id === variant.id)
            const sources = queue.sources.filter(({ id }) =>
              own.some((spec) => spec.source_id === id),
            )
            const chosen = own.filter(
              (spec) =>
                selected.has(tick(spec)) &&
                spec.review_status === 'unreviewed' &&
                spec.individual_reasons.length === 0,
            )
            const heading = `${variant.model} ${variant.model_year} ${variant.trim}`
            return (
              <article key={variant.id} aria-label={`${variant.model} ${exactName(variant)}`}>
                <h3>{heading}</h3>
                <p className="note">
                  {variant.engine} · {variant.transmission} · Market {variant.market_code} · Generation{' '}
                  {variant.generation}
                </p>
                {sources.map((source) => (
                  <details key={source.id}>
                    <summary>About this source</summary>
                    <p className="note">
                      {source.title} · Publisher {source.publisher ?? 'unknown'} · Market{' '}
                      {source.market_code} · Captured {source.captured_at}
                      {source.content_sha256 && <> · SHA-256 {source.content_sha256.slice(0, 12)}…</>}
                    </p>
                    <ul>
                      {source.caveats.map((caveat) => (
                        <li key={caveat}>{caveat}</li>
                      ))}
                    </ul>
                  </details>
                ))}
                {reviewer && own.some((spec) => spec.review_status === 'unreviewed') && (
                  <p className="batch">
                    <button disabled={chosen.length === 0} onClick={() => setBatch(chosen)}>
                      Compare and verify selected ({chosen.length})
                    </button>{' '}
                    <span className="note">
                      Tick values you have checked. Conflicts, picture readings and values with a note
                      need their own decision.
                    </span>
                  </p>
                )}
                {shown.length === 0 ? (
                  <p>No values match this filter.</p>
                ) : (
                  <div className="scroll">
                    <table>
                      <thead>
                        <tr>
                          <th scope="col">Select</th>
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
                            selected={selected.has(tick(spec))}
                            onSelect={(on) => select(tick(spec), on)}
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
        </>
      )}
      {batch && reviewer && (
        <BatchDialog
          variant={queue.variants.find(({ id }) => id === batch[0].variant_id)!}
          claims={batch}
          sources={queue.sources}
          reviewer={reviewer}
          onClose={() => setBatch(null)}
          onVerified={async () => {
            setBatch(null)
            setSelected(new Set())
            await load()
          }}
        />
      )}
    </section>
  )
}
