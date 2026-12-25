import { useEffect, useRef, useState } from 'react'
import {
  fetchDiagnostics,
  type DiagnosticsSummary,
  type TraceDetail,
  type TraceRow,
} from './api'
import { ErrorBoundary } from './ErrorBoundary'
import { ReviewerSignIn, type Reviewer } from './ReviewerSignIn'

const ms = (value: number) =>
  value < 100 ? `${value.toFixed(1)} ms` : `${Math.round(value).toLocaleString('en')} ms`
const tokens = (value: number | null) => (value === null ? 'not reported' : value.toLocaleString('en'))
const share = ({ part, whole }: { part: number; whole: number }) =>
  whole ? `${part} of ${whole} (${Math.round((100 * part) / whole)}%)` : '0 of 0'

function cost({ amount, billing, complete, currency }: DiagnosticsSummary['usage'][number]['cost']) {
  if (amount === null) return 'unknown: no price'
  if (billing === 'local') return `${amount} ${currency} (local, no API bill)`
  return `${complete ? '' : 'at least '}${amount} ${currency}`
}

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  if (rows.length === 0) return <p className="note">None yet.</p>
  return (
    <table>
      <thead>
        <tr>
          {head.map((name) => (
            <th key={name}>{name}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row, index) => (
          <tr key={index}>
            {row.map((cell, column) => (
              <td key={column}>{cell}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function SummaryTables({ summary }: { summary: DiagnosticsSummary }) {
  const { feedback } = summary
  return (
    <>
      <h3>Traces</h3>
      <Table
        head={['Workflow', 'OK', 'Error', 'Rejected', 'p50', 'p95']}
        rows={Object.entries(summary.traces).map(([name, counts]) => [
          name,
          counts.ok ?? 0,
          counts.error ?? 0,
          counts.rejected ?? 0,
          summary.latency[name] ? ms(summary.latency[name].p50_ms) : '–',
          summary.latency[name] ? ms(summary.latency[name].p95_ms) : '–',
        ])}
      />
      <h3>Answers and feedback</h3>
      <Table
        head={['Measure', 'Value']}
        rows={[
          ['Fallback: no sentence of the model was accepted', share(summary.fallback)],
          ['Needed a second attempt', share(summary.retried)],
          ['Rated good / bad', `${feedback.up} / ${feedback.down}`],
          ['Ratings corrected', feedback.corrected],
          ['Proposed cases waiting for a person', feedback.candidates.proposed ?? 0],
          ...Object.entries(summary.errors).map(([name, count]) => [`Problem: ${name}`, count]),
        ]}
      />
      <h3>Model usage</h3>
      <Table
        head={['Role', 'Model', 'Calls', 'Prompt tokens', 'Generated tokens', 'Inference p50 / p95', 'Cost']}
        rows={summary.usage.map((use) => {
          const counted = use.calls > use.calls_without_tokens
          return [
            use.role,
            use.model ?? 'unknown',
            use.calls_without_tokens
              ? `${use.calls} (${use.calls_without_tokens} without token counts)`
              : use.calls,
            tokens(counted ? use.prompt_tokens : null),
            tokens(counted ? use.output_tokens : null),
            use.inference ? `${ms(use.inference.p50_ms)} / ${ms(use.inference.p95_ms)}` : 'not reported',
            cost(use.cost),
          ]
        })}
      />
      <p className="note">{summary.cost_note}</p>
      <h3>Guardrail decisions</h3>
      <Table
        head={['Step', 'Category', 'Action', 'Reason', 'Count']}
        rows={summary.guardrails.map((g) => [g.stage, g.category, g.action, g.reason, g.count])}
      />
    </>
  )
}

function TraceSteps({ trace }: { trace: TraceDetail }) {
  const whole = Math.max(trace.duration_ms, 0.01)
  const section = useRef<HTMLElement>(null)
  useEffect(() => {
    // The braces matter: newer browsers return a Promise here, and React would call it as a cleanup.
    section.current?.scrollIntoView({ block: 'nearest' })
  }, [trace])
  return (
    <section aria-label="Trace steps" ref={section}>
      <h3>
        Trace <span className="trace-id">{trace.trace_id}</span>
      </h3>
      {trace.origin_trace_id && (
        <p className="note">
          Judges the answer of <span className="trace-id">{trace.origin_trace_id}</span>
        </p>
      )}
      {trace.judged_by.length > 0 && (
        <p className="note">
          Judged by <span className="trace-id">{trace.judged_by.join(', ')}</span>
        </p>
      )}
      <table>
        <thead>
          <tr>
            <th>Step</th>
            <th>Duration</th>
            <th>When</th>
            <th>Details</th>
          </tr>
        </thead>
        <tbody>
          {trace.spans.map((span) => (
            <tr key={span.span_id}>
              <th style={{ paddingLeft: `${0.5 + span.depth * 1.25}rem` }}>{span.name}</th>
              <td>{ms(span.duration_ms)}</td>
              <td className="timeline" title={`Starts at ${ms(span.start_ms)}`}>
                <span
                  aria-hidden="true"
                  style={{
                    marginLeft: `${Math.min(98, (100 * span.start_ms) / whole)}%`,
                    width: `${(100 * span.duration_ms) / whole}%`,
                  }}
                />
              </td>
              <td className="note">
                {span.status !== 'ok' && (
                  <strong className="rejected">
                    {span.status}: {span.error_category}{' '}
                  </strong>
                )}
                {span.name === 'llm_generation' &&
                  `prompt tokens: ${tokens(span.prompt_tokens)}, generated tokens: ${tokens(span.output_tokens)}, `}
                {Object.entries(span.attributes)
                  .filter(([, value]) => value !== null)
                  .map(([name, value]) => `${name}: ${value}`)
                  .join(', ')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

export function DiagnosticsView() {
  const [reviewer, setReviewer] = useState<Reviewer | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [summary, setSummary] = useState<DiagnosticsSummary | null>(null)
  const [traces, setTraces] = useState<TraceRow[]>([])
  const [selected, setSelected] = useState<string | null>(null)
  const [detail, setDetail] = useState<TraceDetail | null>(null)
  const [error, setError] = useState('')
  const token = reviewer?.token

  useEffect(() => {
    if (!token) return
    const abort = new AbortController()
    async function load(reader: string) {
      try {
        const [metrics, rows] = await Promise.all([
          fetchDiagnostics<DiagnosticsSummary>(reader, 'summary', abort.signal),
          fetchDiagnostics<TraceRow[]>(reader, 'traces', abort.signal),
        ])
        if (abort.signal.aborted) return
        setSummary(metrics)
        setTraces(rows)
        setError('')
      } catch {
        if (!abort.signal.aborted) setError('Could not load the diagnostics.')
      }
    }
    void load(token)
    return () => abort.abort()
  }, [token, refresh])

  useEffect(() => {
    setDetail(null)
    if (!token || !selected) return
    const abort = new AbortController()
    async function load(reader: string, id: string) {
      try {
        const trace = await fetchDiagnostics<TraceDetail>(reader, `traces/${id}`, abort.signal)
        if (abort.signal.aborted) return // another trace was chosen meanwhile
        setDetail(trace)
        setError('')
      } catch {
        if (!abort.signal.aborted) setError('Could not load this trace.')
      }
    }
    void load(token, selected)
    return () => abort.abort()
  }, [token, selected])

  return (
    <section>
      <h2>Diagnostics</h2>
      <p>
        How the assistant and the judge have worked on this computer. No question or answer is kept
        in a trace.
      </p>
      <ReviewerSignIn reviewer={reviewer} onChange={setReviewer} />
      {error && <p role="alert">{error}</p>}
      {reviewer && summary && (
        <>
          <button onClick={() => setRefresh(refresh + 1)}>Refresh</button>
          <SummaryTables summary={summary} />
          <h3>Latest traces</h3>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Trace</th>
                  <th>Started</th>
                  <th>Workflow</th>
                  <th>Status</th>
                  <th>Duration</th>
                  <th>Tokens in / out</th>
                  <th>Mode</th>
                  <th>Rating</th>
                </tr>
              </thead>
              <tbody>
                {traces.map((row) => (
                  <tr key={row.trace_id}>
                    <td>
                      <button
                        className="trace-id"
                        aria-label={`Show trace ${row.trace_id}`}
                        aria-pressed={selected === row.trace_id}
                        onClick={() => setSelected(row.trace_id)}
                      >
                        {row.trace_id.slice(0, 8)}
                      </button>
                    </td>
                    <td>{new Date(row.started_at).toLocaleString()}</td>
                    <td>
                      {row.workflow} {row.case_key}
                    </td>
                    <td className={row.status === 'ok' ? 'verified' : 'rejected'}>
                      {row.status}
                      {row.error_category && `: ${row.error_category}`}
                    </td>
                    <td>{ms(row.duration_ms)}</td>
                    <td>
                      {row.model_calls
                        ? `${tokens(row.prompt_tokens)} / ${tokens(row.output_tokens)}`
                        : 'model not called'}
                    </td>
                    <td>{row.mode ?? '–'}</td>
                    <td>{row.rating ?? '–'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ErrorBoundary message="This trace could not be shown." resetKey={selected}>
            {detail && <TraceSteps trace={detail} />}
          </ErrorBoundary>
        </>
      )}
    </section>
  )
}
