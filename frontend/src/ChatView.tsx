import { useEffect, useRef, useState, type FormEvent } from 'react'
import { askQuestion, fetchCoverage, type ChatAnswer, type Coverage } from './api'
import { ChatAnswerView } from './ChatAnswerView'

interface Turn {
  id: number
  question: string
  answer?: ChatAnswer
  error?: string
}

const list = new Intl.ListFormat('es', { type: 'conjunction' })

/** What the assistant covers depends on what people have verified, so it is never written here. */
function introduction(coverage: Coverage | null): string {
  if (!coverage) return 'Responde solo con datos verificados por una persona.'
  if (!coverage.vehicles.length) return 'Todavía no hay datos verificados, así que no puede responder.'
  const names = coverage.vehicles.map(({ model, model_year }) => `${model} ${model_year}`)
  const adverts = coverage.listings
    ? ` También busca entre ${coverage.listings} avisos observados, que muestran precios pedidos y no datos verificados.`
    : ''
  return `Responde con datos verificados de estos vehículos: ${list.format(names)}.${adverts}`
}

export function ChatView({ active = true }: { active?: boolean }) {
  const [coverage, setCoverage] = useState<Coverage | null>(null)
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const latest = useRef<HTMLLIElement>(null)
  const busy = turns.some((turn) => !turn.answer && !turn.error)

  useEffect(() => {
    latest.current?.scrollIntoView({ block: 'nearest' })
  }, [turns])

  // Read again when the view comes back: a review may have changed what is covered.
  useEffect(() => {
    if (!active) return
    const controller = new AbortController()
    fetchCoverage(controller.signal)
      .then(setCoverage)
      .catch(() => {}) // the assistant works without the introduction
    return () => controller.abort()
  }, [active])

  async function ask(question: string) {
    const id = turns.length
    const update = (change: Partial<Turn>) =>
      setTurns((all) => all.map((turn) => (turn.id === id ? { ...turn, ...change } : turn)))
    setTurns((all) => [...all, { id, question }])
    setDraft('')
    try {
      update({ answer: await askQuestion(question) })
    } catch (failure) {
      const message = failure instanceof Error ? failure.message : ''
      update({ error: message || 'No se pudo obtener una respuesta.' })
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    const question = draft.trim()
    if (question.length >= 3 && !busy) void ask(question)
  }

  return (
    <section className="chat" lang="es">
      <h2>Asistente</h2>
      <p>
        {introduction(coverage)} Cada pregunta se responde por separado, así que nombrá siempre el
        vehículo.
      </p>
      {coverage && coverage.examples.length > 0 && (
        <div className="examples" aria-label="Preguntas de ejemplo" role="group">
          {coverage.examples.map((example) => (
            <button key={example} disabled={busy} onClick={() => void ask(example)}>
              {example}
            </button>
          ))}
        </div>
      )}
      <ol className="conversation" aria-live="polite">
        {turns.map((turn, index) => (
          <li key={turn.id} ref={index === turns.length - 1 ? latest : undefined}>
            <p className="question">{turn.question}</p>
            {turn.answer && <ChatAnswerView answer={turn.answer} question={turn.question} />}
            {turn.error && (
              <p role="alert">
                {turn.error}{' '}
                <button disabled={busy} onClick={() => void ask(turn.question)}>
                  Reintentar
                </button>
              </p>
            )}
            {!turn.answer && !turn.error && (
              <p className="note">Buscando evidencia y redactando… La primera vez puede tardar más.</p>
            )}
          </li>
        ))}
      </ol>
      <form className="composer" onSubmit={submit}>
        <input
          aria-label="Tu pregunta"
          placeholder="Preguntá por un dato técnico, un aviso o tu presupuesto"
          minLength={3}
          maxLength={500}
          required
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
        <button disabled={busy}>Enviar</button>
      </form>
    </section>
  )
}
