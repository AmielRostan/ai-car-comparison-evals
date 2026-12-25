import { useEffect, useRef, useState, type FormEvent } from 'react'
import { askQuestion, type ChatAnswer } from './api'
import { ChatAnswerView } from './ChatAnswerView'

// Written for this screen; not taken from the golden dataset.
const EXAMPLES = [
  'Comparame la potencia y la caja del Taos Highline con las del Tiguan Trendline',
  '¿Cuánto mide el Taos Highline Bi Tono?',
  '¿Qué versiones tienen tracción integral?',
  '¿Qué cilindrada tiene el Taos Highline Bi Tono?',
]

interface Turn {
  id: number
  question: string
  answer?: ChatAnswer
  error?: string
}

export function ChatView() {
  const [turns, setTurns] = useState<Turn[]>([])
  const [draft, setDraft] = useState('')
  const latest = useRef<HTMLLIElement>(null)
  const busy = turns.some((turn) => !turn.answer && !turn.error)

  useEffect(() => {
    latest.current?.scrollIntoView({ block: 'nearest' })
  }, [turns])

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
        Responde con datos verificados de las fichas del Tiguan Allspace 2018 y el Taos 2023. Cada
        pregunta se responde por separado, así que nombrá siempre el vehículo.
      </p>
      <div className="examples" aria-label="Preguntas de ejemplo" role="group">
        {EXAMPLES.map((example) => (
          <button key={example} disabled={busy} onClick={() => void ask(example)}>
            {example}
          </button>
        ))}
      </div>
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
          placeholder="Escribí una pregunta sobre un dato técnico"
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
