import type { ChatAnswer, Citation, WarningKind } from './api'
import { FeedbackControls } from './FeedbackControls'

const WARNING_TITLES: Record<WarningKind, string> = {
  missing: 'Evidencia incompleta',
  disputed: 'Dato en disputa',
  pending: 'Dato sin verificar',
  no_trim: 'La fuente no distingue versiones',
  not_covered: 'Sin evidencia',
  premise: 'La pregunta contiene un dato que no coincide',
  fallback: 'Datos sin redactar',
  guardrail: 'Protección del asistente',
}

const MODES: Record<ChatAnswer['generation']['mode'], string> = {
  model: 'Redactado por el modelo y controlado por el sistema',
  mixed: 'Redactado en parte por el modelo; el sistema completó el resto',
  fallback: 'Escrito por el sistema, porque el texto del modelo no pasó los controles',
  no_model: 'Escrito por el sistema, porque no hay datos verificados para redactar',
  guarded: 'Escrito por el sistema, sin usar el modelo, por las indicaciones que incluye la pregunta',
}

const KINDS: Record<ChatAnswer['evidence'][number]['kind'], string> = {
  fact: 'verificado',
  disputed: 'en disputa',
  pending: 'sin verificar',
  missing: 'no informado',
}

// The local copy is the exact file that was reviewed; a website can change.
const pdfLink = (citation: Citation) =>
  `/api/v1/sources/${citation.source_id}/file` +
  (citation.page_number ? `#page=${citation.page_number}` : '')

const pageName = (citation: Citation) =>
  citation.page_number ? `página ${citation.page_number}` : 'documento completo'

export function ChatAnswerView({ answer, question }: { answer: ChatAnswer; question: string }) {
  const links = (numbers: number[]) =>
    answer.citations
      .filter((citation) => numbers.includes(citation.number))
      .map((citation) => (
        <span key={citation.number}>
          {' '}
          <a
            href={pdfLink(citation)}
            target="_blank"
            rel="noreferrer"
            aria-label={`Fuente ${citation.number}: ${citation.source_title}, ${pageName(citation)}`}
          >
            [{citation.number}]
          </a>
        </span>
      ))

  // Warnings are also statements; show each one once, in its own box.
  const warned = new Set(answer.warnings.map((warning) => warning.message))
  const plain = answer.statements.filter((statement) => !warned.has(statement.text))
  const { generation } = answer

  return (
    <div className="answer">
      {plain.length > 0 && (
        <ul>
          {plain.map((statement, index) => (
            <li key={index}>
              {statement.text}
              {links(statement.citations)}
            </li>
          ))}
        </ul>
      )}
      {answer.warnings.map((warning, index) => (
        <p className="caution" key={index}>
          <strong>⚠ {WARNING_TITLES[warning.kind]}.</strong> {warning.message}
          {links(answer.statements.find(({ text }) => text === warning.message)?.citations ?? [])}
        </p>
      ))}
      {answer.citations.length > 0 && (
        <ol className="sources" aria-label="Fuentes">
          {answer.citations.map((citation) => (
            <li key={citation.number} value={citation.number}>
              <a href={pdfLink(citation)} target="_blank" rel="noreferrer">
                {citation.source_title}, {pageName(citation)}
              </a>
              {citation.source_url && (
                <>
                  {' '}
                  <a className="note" href={citation.source_url} target="_blank" rel="noreferrer">
                    (sitio original)
                  </a>
                </>
              )}
            </li>
          ))}
        </ol>
      )}
      {answer.feedback_token && (
        <FeedbackControls
          traceId={answer.trace_id}
          token={answer.feedback_token}
          question={question}
        />
      )}
      <details>
        <summary>Cómo se generó esta respuesta</summary>
        <p className="note">
          {MODES[generation.mode]}.
          {generation.model &&
            ` Modelo ${generation.model}, ${(generation.duration_ms / 1000).toFixed(1)} s, intentos: ${generation.attempts}.`}
        </p>
        <p className="note">Identificador de la respuesta: {answer.trace_id}</p>
        {generation.rejected.length > 0 && (
          <>
            <p className="note">Motivos por los que se descartaron oraciones del modelo:</p>
            <ul className="note">
              {[...new Set(generation.rejected.flat())].map((problem) => (
                <li key={problem}>{problem}</li>
              ))}
            </ul>
          </>
        )}
        {answer.evidence.length > 0 && (
          <>
            <p className="note">Evidencia consultada:</p>
            <ul className="note">
              {answer.evidence.map((item) => (
                <li key={item.id}>
                  {item.label},{' '}
                  {answer.variants
                    .filter(({ id }) => item.variant_ids.includes(id))
                    .map(({ label }) => label)
                    .join(', ')}
                  : {item.claims.map((claim) => claim.value).filter(Boolean).join(' / ') || '—'} (
                  {KINDS[item.kind]})
                </li>
              ))}
            </ul>
          </>
        )}
      </details>
    </div>
  )
}
