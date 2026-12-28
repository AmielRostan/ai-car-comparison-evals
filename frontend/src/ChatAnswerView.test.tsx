// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, test } from 'vitest'
import type { ChatAnswer } from './api'
import { ChatAnswerView } from './ChatAnswerView'

afterEach(cleanup)

const evidence = (id: string, label: string, kind: 'fact' | 'disputed', claims: object[]) => ({
  id,
  kind,
  label,
  variant_ids: [1],
  claims,
})

const answer = {
  answer: '',
  statements: [
    { text: 'La Captiva LTZ 2018 mide 1.849 mm (sin espejos) de ancho.', origin: 'model', citations: [] },
  ],
  citations: [],
  variants: [{ id: 1, label: 'Captiva LTZ 2018' }],
  evidence: [
    evidence('E1', 'ancho', 'fact', [{ value: '1.849 mm', page_number: 7, condition: 'sin espejos' }]),
    evidence('E2', 'largo', 'fact', [{ value: '4.673 mm', page_number: 7 }]),
    evidence('E3', 'cilindrada', 'disputed', []),
  ],
  warnings: [],
  generation: { mode: 'model', model: 'm', attempts: 1, rejected: [], duration_ms: 1 },
  trace_id: 't',
  feedback_token: null,
} as unknown as ChatAnswer

test('the evidence shows each value with its condition, and no disputed value', () => {
  const { container } = render(<ChatAnswerView answer={answer} question="x" />)
  expect(screen.getByText(/mide 1.849 mm \(sin espejos\)/)).toBeTruthy()
  const shown = [...container.querySelectorAll('details li')].map((item) => item.textContent)
  expect(shown).toEqual([
    'ancho, Captiva LTZ 2018: 1.849 mm (sin espejos) (verificado)',
    'largo, Captiva LTZ 2018: 4.673 mm (verificado)',
    'cilindrada, Captiva LTZ 2018: — (en disputa)',
  ])
})

test('a comparison is a table with cited cells, and its facts are not repeated below', () => {
  const compared: ChatAnswer = {
    ...answer,
    statements: [
      { text: 'Potencia, Captiva LTZ 2018: 184 CV.', origin: 'system', citations: [1], in_table: true },
      { text: 'Potencia: el valor más alto es 220 CV.', origin: 'system', citations: [1] },
    ],
    citations: [
      { number: 1, source_id: 5, source_title: 'Catálogo', source_url: null, page_number: 7 },
    ],
    comparison: {
      columns: ['Captiva LTZ 2018', 'CR-V LX 2WD 2016'],
      rows: [
        {
          label: 'potencia',
          cells: [
            { text: '184 CV', kind: 'fact', citations: [1] },
            { text: null, kind: 'missing', citations: [] },
          ],
        },
      ],
    },
  }
  render(<ChatAnswerView answer={compared} question="x" />)
  expect(screen.getAllByRole('columnheader').map((cell) => cell.textContent)).toEqual([
    'Dato',
    'Captiva LTZ 2018',
    'CR-V LX 2WD 2016',
  ])
  expect(screen.getAllByRole('cell').map((cell) => cell.textContent)).toEqual([
    '184 CV [1]',
    'sin dato verificado',
  ])
  expect(screen.queryByText(/Potencia, Captiva/)).toBeNull()
  expect(screen.getByText(/el valor más alto es 220 CV/)).toBeTruthy()
})
