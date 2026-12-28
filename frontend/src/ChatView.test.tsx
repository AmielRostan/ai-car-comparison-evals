// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import { ChatView } from './ChatView'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const covering = (body: object) => {
  const fetching = vi.fn(async () => Response.json(body))
  vi.stubGlobal('fetch', fetching)
  return fetching
}

test('the introduction and the examples come from the verified coverage', async () => {
  covering({
    vehicles: [
      { model: 'CR-V', model_year: 2016, trims: ['LX 2WD'] },
      { model: 'Captiva', model_year: 2018, trims: ['LTZ'] },
    ],
    examples: ['¿Qué dimensiones tiene CR-V LX 2WD 2016?'],
  })
  render(<ChatView />)
  expect(await screen.findByText(/estos vehículos: CR-V 2016 y Captiva 2018\./)).toBeTruthy()
  expect(screen.getByRole('button', { name: '¿Qué dimensiones tiene CR-V LX 2WD 2016?' })).toBeTruthy()
  expect(document.body.textContent).not.toMatch(/Tiguan|Taos/)
})

test('the coverage is read again when the view comes back', async () => {
  const fetching = covering({ vehicles: [], examples: [] })
  const { rerender } = render(<ChatView active />)
  expect(await screen.findByText(/Todavía no hay datos verificados/)).toBeTruthy()
  rerender(<ChatView active={false} />)
  expect(fetching).toHaveBeenCalledTimes(1)
  rerender(<ChatView active />)
  expect(fetching).toHaveBeenCalledTimes(2)
})

test('the assistant can be used without the coverage', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('offline'))))
  render(<ChatView />)
  expect(screen.getByText(/Responde solo con datos verificados/)).toBeTruthy()
  expect(screen.queryByRole('group', { name: 'Preguntas de ejemplo' })).toBeNull()
  expect(screen.getByLabelText('Tu pregunta')).toBeTruthy()
})
