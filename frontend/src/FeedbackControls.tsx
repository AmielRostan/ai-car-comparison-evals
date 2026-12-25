import { useState } from 'react'
import { proposeCase, sendFeedback, type Rating, type Reason } from './api'

const REASONS: Record<Reason, string> = {
  wrong_value: 'Un valor es incorrecto',
  wrong_vehicle: 'Habla de otro vehículo o versión',
  missing_data: 'Falta un dato que pedí',
  bad_source: 'La fuente no corresponde',
  unclear: 'No se entiende',
  other: 'Otro motivo',
}

interface Props {
  traceId: string
  token: string
  question: string
}

export function FeedbackControls({ traceId, token, question }: Props) {
  const [rating, setRating] = useState<Rating | null>(null)
  const [reason, setReason] = useState<Reason | null>(null)
  const [proposed, setProposed] = useState(false)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')

  // One request at a time. The server also ignores a repeated opinion.
  async function save(action: () => Promise<void>, done: string) {
    if (busy) return
    setBusy(true)
    setMessage('')
    try {
      await action()
      setMessage(done)
    } catch {
      setMessage('No se pudo guardar. Probá de nuevo.')
    } finally {
      setBusy(false)
    }
  }

  function rate(next: Rating, why: Reason | null) {
    if (next === rating && why === reason) return
    void save(async () => {
      await sendFeedback(traceId, token, next, why)
      setRating(next)
      setReason(why)
      if (next === 'up') setProposed(false)
    }, rating ? 'Opinión corregida.' : 'Gracias por tu opinión.')
  }

  return (
    <div className="feedback" role="group" aria-label="Tu opinión sobre esta respuesta">
      <div className="actions">
        <button
          aria-label="Buena respuesta"
          aria-pressed={rating === 'up'}
          disabled={busy}
          onClick={() => rate('up', null)}
        >
          👍
        </button>
        <button
          aria-label="Mala respuesta"
          aria-pressed={rating === 'down'}
          disabled={busy}
          onClick={() => rate('down', rating === 'down' ? reason : null)}
        >
          👎
        </button>
        {rating === 'down' && (
          <select
            aria-label="Motivo"
            disabled={busy}
            value={reason ?? ''}
            onChange={(event) => rate('down', (event.target.value || null) as Reason | null)}
          >
            <option value="">Motivo (opcional)</option>
            {Object.entries(REASONS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        )}
        <span className="note" role="status">
          {message}
        </span>
      </div>
      {rating === 'down' && !proposed && (
        <p className="note">
          <button
            disabled={busy}
            onClick={() =>
              void save(async () => {
                await proposeCase(traceId, token, question)
                setProposed(true)
              }, 'Propuesta enviada.')
            }
          >
            Proponer como caso de evaluación
          </button>{' '}
          Guarda tu pregunta en este equipo para que una persona la revise. No incluyas datos
          personales.
        </p>
      )}
      {proposed && (
        <p className="note">Propuesta para revisión. Si cambiás a 👍 antes de eso, se retira.</p>
      )}
    </div>
  )
}
