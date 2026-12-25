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

export interface Variant {
  id: number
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
  original_text: string | null
  original_unit: string | null
  page_number: number | null
  source_locator: string | null
  source_excerpt: string | null
  extraction_method: 'pdf_text' | 'image_transcription' | null
  extraction_note: string | null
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
  variants: Variant[]
  sources: Source[]
  specifications: Specification[]
  missing_fields: MissingField[]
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

export interface Citation {
  number: number
  source_id: number
  source_title: string
  source_url: string | null
  page_number: number | null
}

export interface ChatAnswer {
  trace_id: string
  feedback_token: string | null
  answer: string
  statements: { text: string; origin: 'model' | 'system'; citations: number[] }[]
  citations: Citation[]
  variants: { id: number; label: string }[]
  evidence: {
    id: string
    kind: 'fact' | 'disputed' | 'pending' | 'missing'
    label: string
    variant_ids: number[]
    claims: { value: string; page_number: number | null }[]
  }[]
  warnings: { kind: WarningKind; message: string }[]
  generation: {
    mode: 'model' | 'mixed' | 'fallback' | 'no_model' | 'guarded'
    model: string | null
    attempts: number
    rejected: string[][]
    duration_ms: number
  }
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
