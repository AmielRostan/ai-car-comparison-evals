export type ReviewStatus = 'unreviewed' | 'verified' | 'rejected'
export type Decision = 'verified' | 'rejected' | 'reopened'

export interface VehicleCandidate {
  id: number
  slug: string
  make: string
  name: string
  candidate_year_from: number
  candidate_year_to: number | null
  review_status: ReviewStatus
}

export interface Model {
  slug: string
  name: string
}

export interface Variant {
  id: number
  model_slug: string
  model: string
  generation: string
  model_year: number
  engine: string
  transmission: string
  trim: string
  market_code: string
}

export interface Source {
  id: number
  title: string | null
  file_name: string | null
  url: string | null
  captured_at: string
  publisher: string | null
  market_code: string
  content_sha256: string | null
  caveats: string[]
}

export interface Specification {
  id: number
  version: string
  variant_id: number
  source_id: number
  spec_key: string
  label: string
  value: string
  unit: string | null
  original_text: string | null
  original_unit: string | null
  page_number: number | null
  source_locator: string | null
  source_excerpt: string | null
  extraction_method: 'pdf_text' | 'image_transcription' | null
  extraction_note: string | null
  condition: string | null // printed by the source, shown with the value once verified
  review_status: ReviewStatus
  reviewed_by: string | null
  reviewed_at: string | null
  review_reason: string | null
  conflicts: {
    specification_id: number
    value: string
    page_number: number | null
    review_status: ReviewStatus
  }[]
  individual_reasons: string[]
  history: {
    decision: Decision
    reviewer: string
    decided_at: string
    reason: string | null
    value_seen: string
  }[]
}

export interface MissingField {
  variant_id: number
  source_id: number
  spec_key: string
  label: string
  explanation: string | null
}

export interface ReviewQueue {
  models: Model[]
  variants: Variant[]
  sources: Source[]
  specifications: Specification[]
  missing_fields: MissingField[]
}

export type MappingStatus = 'pending' | 'approved' | 'rejected'
export type MappingChoice = 'approved' | 'rejected' | 'reversed'

export interface MappingClaim {
  spec_key: string
  label: string
  value: string
  original_text: string | null
  original_unit: string | null
  page_number: number | null
  source_locator: string | null
  extraction_method: string | null
  note: string | null
  held_because: string | null
}

export interface Mapping {
  id: string
  version: string
  status: MappingStatus
  model_slug: string
  model: string
  model_year: number
  trim: string
  engine: string | null
  transmission: string | null
  confidence: 'low' | 'medium' | 'high'
  needs_evidence: boolean
  rationale: string
  uncertainties: string[]
  evidence: {
    stance: 'supports' | 'contradicts' | 'context'
    url: string
    title: string
    publisher: string
    published: string | null
    access: 'read' | 'refused'
    quote: string | null
    note: string | null
  }[]
  source: {
    title: string
    publisher: string
    url: string
    published: string | null
    published_basis: string | null
    market_basis: string
    content_sha256: string
    has_local_copy: boolean
    caveats: string[]
  }
  claims: MappingClaim[]
  dependents: { pending: number; verified: number; rejected: number }
  history: {
    decision: MappingChoice
    reviewer: string
    decided_at: string
    reason: string | null
    reviewer_evidence: { url: string; quote: string } | null
    effect: string
  }[]
}

export interface ModelCounts {
  slug: string
  model: string
  imported: number
  pending: number
  verified: number
  rejected: number
  quarantined: number
}

export interface MappingOverview {
  claims_available: boolean
  counts: ModelCounts[]
  mappings: Mapping[]
  quarantined: { model: string; variant: string; label: string; value: string; reason: string }[]
}

export type WarningKind =
  | 'missing'
  | 'disputed'
  | 'pending'
  | 'no_trim'
  | 'not_covered'
  | 'premise'
  | 'fallback'
  | 'guardrail'
  | 'listing'

export interface Citation {
  number: number
  source_id: number
  source_title: string
  source_url: string | null
  page_number: number | null
}

export interface Listing {
  id: number
  model_slug: string
  make: string
  model: string
  body: 'suv' | 'sedan'
  title: string | null
  year: number | null
  trim: string | null
  price: number
  currency: 'USD' | 'ARS'
  mileage_km: number | null
  location: string | null
  site: string
  url: string | null
  observed_at: string
  days_since_observed: number
  confidence: 'low' | 'medium' | 'high' | null
  reviewed: boolean
  warnings: string[]
  duplicate_of: number | null
}

export interface FoundListing extends Listing {
  fit: 'listed' | 'within' | 'above' | 'other_currency'
  price_usd: number | null
}

export interface ListingOverview {
  listings: Listing[]
  notice: string
}

export interface ChatAnswer {
  listings?: { items: FoundListing[]; exchange_rate: number | null }
  trace_id: string
  feedback_token: string | null
  answer: string
  statements: {
    text: string
    origin: 'model' | 'system'
    citations: number[]
    in_table?: boolean // already a cell of the comparison
  }[]
  citations: Citation[]
  variants: { id: number; label: string }[]
  evidence: {
    id: string
    kind: 'fact' | 'disputed' | 'pending' | 'missing'
    label: string
    variant_ids: number[]
    claims: { value: string; page_number: number | null; condition?: string }[]
  }[]
  warnings: { kind: WarningKind; message: string }[]
  generation: {
    mode: 'model' | 'mixed' | 'fallback' | 'no_model' | 'guarded' | 'table' | 'listings'
    model: string | null
    attempts: number
    rejected: string[][]
    duration_ms: number
  }
  comparison?: {
    columns: string[]
    rows: {
      label: string
      cells: {
        text: string | null
        kind: 'fact' | 'disputed' | 'pending' | 'missing'
        citations: number[]
      }[]
    }[]
  }
}

/** Vehicles with verified values today, and questions that those values answer. */
export interface Coverage {
  listings?: number
  vehicles: { model: string; model_year: number; trims: string[] }[]
  examples: string[]
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await fetch(`/api/v1${path}`, init)
  if (!response.ok) {
    const body = await response.json().catch(() => null)
    const message =
      typeof body?.detail === 'string'
        ? body.detail
        : `Request failed with status ${response.status}.`
    throw new ApiError(response.status, message)
  }
  return response
}

export async function fetchVehicleCandidates(signal: AbortSignal): Promise<VehicleCandidate[]> {
  return (await request('/vehicle-candidates', { signal })).json()
}

export async function fetchListings(signal?: AbortSignal): Promise<ListingOverview> {
  return (await request('/listings', { signal })).json()
}

export async function fetchCoverage(signal?: AbortSignal): Promise<Coverage> {
  return (await request('/chat/coverage', { signal })).json()
}

export async function fetchReviewQueue(signal?: AbortSignal): Promise<ReviewQueue> {
  return (await request('/specifications', { signal })).json()
}

export async function fetchReviewerName(token: string): Promise<string> {
  const response = await request('/reviewer', { headers: { Authorization: `Bearer ${token}` } })
  return (await response.json()).name
}

export async function sendDecision(
  token: string,
  specification: Specification,
  decision: Decision,
  reason: string,
): Promise<void> {
  await request(`/specifications/${specification.id}/decisions`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ decision, version: specification.version, reason: reason || null }),
  })
}

const postAs = (token: string, path: string, body: object) =>
  request(path, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

/** Verifies exactly these claims, all or none. Sending the same key again changes nothing. */
export async function verifyBatch(
  token: string,
  key: string,
  claims: Specification[],
  reason: string,
): Promise<void> {
  await postAs(token, '/review-batches', {
    key,
    variant_id: claims[0].variant_id,
    claims: claims.map(({ id, version }) => ({ id, version })),
    reason: reason || null,
  })
}

export async function fetchMappings(signal?: AbortSignal): Promise<MappingOverview> {
  return (await request('/mappings', { signal })).json()
}

export async function decideMapping(
  token: string,
  mapping: Mapping,
  decision: MappingChoice,
  details: { reason: string; evidenceUrl?: string; evidenceQuote?: string },
): Promise<string> {
  const response = await postAs(token, `/mappings/${mapping.id}/decisions`, {
    decision,
    version: mapping.version,
    reason: details.reason || null,
    evidence_url: details.evidenceUrl || null,
    evidence_quote: details.evidenceQuote || null,
  })
  return (await response.json()).effect
}

export type Rating = 'up' | 'down'
export type Reason =
  | 'wrong_value'
  | 'wrong_vehicle'
  | 'missing_data'
  | 'bad_source'
  | 'unclear'
  | 'other'

const putJson = (path: string, body: object) =>
  request(path, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })

export async function sendFeedback(
  traceId: string,
  token: string,
  rating: Rating,
  reason: Reason | null,
): Promise<void> {
  await putJson(`/feedback/${traceId}`, { feedback_token: token, rating, reason })
}

export async function proposeCase(traceId: string, token: string, question: string): Promise<void> {
  await putJson(`/feedback/${traceId}/candidate`, { feedback_token: token, question })
}

export interface Percentiles {
  count: number
  p50_ms: number
  p95_ms: number
  max_ms: number
}

export interface DiagnosticsSummary {
  traces: Record<string, Record<string, number>>
  latency: Record<string, Percentiles>
  errors: Record<string, number>
  fallback: { part: number; whole: number }
  retried: { part: number; whole: number }
  guardrails: { stage: string; category: string; action: string; reason: string; count: number }[]
  usage: {
    role: string
    model: string | null
    calls: number
    calls_without_tokens: number
    prompt_tokens: number
    output_tokens: number
    inference: Percentiles | null
    cost: { billing: string; amount: number | null; currency: string; complete: boolean }
  }[]
  cost_note: string
  feedback: { up: number; down: number; corrected: number; candidates: Record<string, number> }
}

export interface TraceRow {
  trace_id: string
  workflow: string
  status: 'ok' | 'error' | 'rejected'
  error_category: string | null
  started_at: string
  duration_ms: number
  mode: string | null
  retries: number
  case_key: string | null
  origin_trace_id: string | null
  model_calls: number
  prompt_tokens: number | null
  output_tokens: number | null
  rating: Rating | null
}

export interface TraceDetail extends TraceRow {
  spans: {
    span_id: string
    depth: number
    name: string
    start_ms: number
    duration_ms: number
    status: string
    error_category: string | null
    attributes: Record<string, string | number | boolean | null>
    prompt_tokens: number | null
    output_tokens: number | null
  }[]
  judged_by: string[]
}

export async function fetchDiagnostics<T>(
  token: string,
  path: string,
  signal: AbortSignal,
): Promise<T> {
  const headers = { Authorization: `Bearer ${token}` }
  return (await request(`/diagnostics/${path}`, { headers, signal })).json()
}

export async function askQuestion(question: string): Promise<ChatAnswer> {
  const response = await request('/chat', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  })
  return response.json()
}
