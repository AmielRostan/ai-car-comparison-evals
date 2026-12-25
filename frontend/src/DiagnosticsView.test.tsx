// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { StrictMode } from 'react'
import { afterEach, beforeEach, expect, test, vi, type MockInstance } from 'vitest'
import { App } from './App'
import type { TraceDetail, TraceRow } from './api'

const FIRST = '4bb23683468e8ca9090f2fe476c8fef9'
const SECOND = 'beb0655dd5405eda2a89fa3cb4865458'

const row = (trace_id: string): TraceRow => ({
  trace_id,
  workflow: 'chat',
  status: 'ok',
  error_category: null,
  started_at: '2026-12-25T15:11:53.837+00:00',
  duration_ms: 100,
  mode: 'model',
  retries: 0,
  case_key: null,
  origin_trace_id: null,
  model_calls: 1,
  prompt_tokens: 551,
  output_tokens: 106,
  rating: null,
})

const detail = (trace_id: string): TraceDetail => ({
  ...row(trace_id),
  judged_by: [],
  spans: [
    {
      span_id: 'a',
      depth: 0,
      name: 'chat_request',
      start_ms: 0,
      duration_ms: 100,
      status: 'ok',
      error_category: null,
      attributes: { mode: 'model' },
      prompt_tokens: null,
      output_tokens: null,
    },
  ],
})

const SUMMARY = {
  traces: {},
  latency: {},
  errors: {},
  fallback: { part: 0, whole: 0 },
  retried: { part: 0, whole: 0 },
  guardrails: [],
  usage: [],
  cost_note: '',
  feedback: { up: 0, down: 0, corrected: 0, candidates: {} },
}

let answers: Record<string, () => unknown>
let logged: MockInstance

beforeEach(() => {
  answers = {
    '/api/v1/reviewer': () => ({ name: 'Tester' }),
    '/api/v1/diagnostics/summary': () => SUMMARY,
    '/api/v1/diagnostics/traces': () => [row(FIRST), row(SECOND)],
    [`/api/v1/diagnostics/traces/${FIRST}`]: () => detail(FIRST),
    [`/api/v1/diagnostics/traces/${SECOND}`]: () => detail(SECOND),
  }
  vi.stubGlobal('fetch', async (path: string) => Response.json(await answers[path]()))
  // jsdom has no scrollIntoView. Newer browsers return a Promise, which broke this screen.
  Element.prototype.scrollIntoView = vi.fn(() => Promise.resolve()) as never
  sessionStorage.setItem('reviewer-token', 'token')
  logged = vi.spyOn(console, 'error').mockImplementation(() => {})
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

async function openDiagnostics() {
  render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
  fireEvent.click(screen.getByRole('button', { name: 'Diagnostics' }))
  await screen.findByRole('button', { name: `Show trace ${FIRST}` })
}

const choose = (id: string) =>
  fireEvent.click(screen.getByRole('button', { name: `Show trace ${id}` }))

test('opens a trace, then another one, then leaves without errors', async () => {
  await openDiagnostics()
  choose(FIRST)
  const steps = await screen.findByRole('region', { name: 'Trace steps' })
  expect(within(steps).getByText(FIRST)).toBeTruthy()
  expect(within(steps).getByText('chat_request')).toBeTruthy()
  expect(Element.prototype.scrollIntoView).toHaveBeenCalled()

  choose(SECOND)
  expect(await screen.findByText(SECOND)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Assistant' }))
  expect(screen.queryByRole('region', { name: 'Trace steps' })).toBeNull()
  expect(logged).not.toHaveBeenCalled()
})

test('a slow answer does not replace the trace chosen after it', async () => {
  let finish = (_: unknown) => {}
  answers[`/api/v1/diagnostics/traces/${FIRST}`] = () => new Promise((resolve) => (finish = resolve))
  await openDiagnostics()
  choose(FIRST)
  choose(SECOND)
  await screen.findByText(SECOND)
  finish(detail(FIRST))
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(screen.getByText(SECOND)).toBeTruthy()
  expect(screen.queryByText(FIRST)).toBeNull()
})

test('a trace that cannot be drawn leaves the rest of the app working', async () => {
  answers[`/api/v1/diagnostics/traces/${FIRST}`] = () => ({ ...detail(FIRST), spans: null })
  await openDiagnostics()
  choose(FIRST)
  expect(await screen.findByText('This trace could not be shown.')).toBeTruthy()
  expect(screen.getByRole('heading', { name: 'Latest traces' })).toBeTruthy()

  choose(SECOND)
  expect(await screen.findByText(SECOND)).toBeTruthy()
  expect(screen.queryByText('This trace could not be shown.')).toBeNull()
})
