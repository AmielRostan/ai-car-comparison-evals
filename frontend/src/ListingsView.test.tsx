// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import type { ChatAnswer, FoundListing, Listing } from './api'
import { ChatAnswerView } from './ChatAnswerView'
import { sortListings } from './ListingsTable'
import { ListingsView } from './ListingsView'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const listing = (id: number, part: Partial<Listing> = {}): Listing => ({
  id,
  model_slug: 'ford-kuga',
  make: 'Ford',
  model: 'Kuga',
  body: 'suv',
  title: null,
  year: 2017,
  trim: null,
  price: 20000 + id,
  currency: 'USD',
  mileage_km: 90000,
  location: null,
  site: 'avisos.example',
  url: `https://avisos.example/${id}`,
  observed_at: '2026-12-25',
  days_since_observed: 3,
  confidence: 'low',
  reviewed: false,
  warnings: [],
  duplicate_of: null,
  ...part,
})

const listings = [
  listing(1, { price: 21_000_000, currency: 'ARS', mileage_km: null }),
  listing(2, { price: 25_000 }),
  listing(3, { price: 19_000, make: 'Volkswagen', model: 'Vento GLI', trim: 'GLI', body: 'sedan' }),
  listing(4, { price: 25_000, duplicate_of: 2 }),
]

const show = async () => {
  vi.stubGlobal('fetch', vi.fn(async () => Response.json({ listings, notice: 'Aviso general.' })))
  const view = render(<ListingsView />)
  await screen.findByText(/Aviso general/)
  return () => [...view.container.querySelectorAll('tbody tr')].map((row) => row.textContent ?? '')
}

test('each advert shows its own currency, date, source and what is unknown', async () => {
  const rows = await show()
  expect(rows()).toHaveLength(3) // the duplicate is hidden
  expect(rows()[2]).toContain('ARS 21.000.000')
  expect(rows()[2]).toContain('sin dato')
  expect(rows()[2]).toContain('Observado el 25/12/2026')
  expect(rows()[2]).toContain('sin revisión humana')
  expect(rows()[0]).toContain('Volkswagen Vento GLI 2017')
  const link = screen.getByRole('link', { name: /Vento GLI/ })
  expect(link.getAttribute('href')).toBe('https://avisos.example/3')
})

test('a price filter needs a currency, and never crosses it', async () => {
  const rows = await show()
  const limit = screen.getByLabelText('Precio hasta') as HTMLInputElement
  expect(limit.disabled).toBe(true)
  fireEvent.change(screen.getByLabelText('Moneda'), { target: { value: 'USD' } })
  fireEvent.change(limit, { target: { value: '20000' } })
  expect(rows()).toHaveLength(1)
  expect(rows()[0]).toContain('USD 19.000')
  fireEvent.change(screen.getByLabelText('Modelo'), { target: { value: 'Kuga' } })
  expect(screen.getByText('Ningún aviso recopilado cumple esos filtros.')).toBeTruthy()
})

test('prices are sorted inside each currency and unknown mileage goes last', () => {
  const ids = (items: Listing[]) => items.map(({ id }) => id)
  expect(ids(sortListings(listings.slice(0, 3), 'price'))).toEqual([3, 2, 1])
  expect(ids(sortListings(listings.slice(0, 3), 'price', 1500))).toEqual([1, 3, 2])
  expect(ids(sortListings(listings.slice(0, 3), 'mileage')).at(-1)).toBe(1)
})

test('an address that is not a web page is not a link', async () => {
  vi.stubGlobal('fetch', vi.fn(async () =>
    Response.json({ listings: [listing(1, { url: 'javascript:alert(1)' })], notice: 'x' }),
  ))
  render(<ListingsView />)
  await screen.findByText('avisos.example')
  expect(screen.queryByRole('link')).toBeNull()
})

test('an answer shows the conclusion, then the adverts, and says when a price is not comparable', () => {
  const found = (id: number, part: Partial<FoundListing>): FoundListing => ({
    ...listing(id),
    fit: 'within',
    price_usd: null,
    ...part,
  })
  const answer = {
    answer: '',
    statements: [{ text: 'Conclusión.', origin: 'system', citations: [] }],
    citations: [],
    variants: [],
    evidence: [],
    warnings: [],
    generation: { mode: 'listings', model: null, attempts: 0, rejected: [], duration_ms: 0 },
    trace_id: 't',
    feedback_token: null,
    listings: {
      exchange_rate: null,
      items: [
        found(1, {}),
        ...[2, 3, 4, 5, 6, 7].map((id) => found(id, { fit: 'other_currency', currency: 'ARS' })),
      ],
    },
  } as unknown as ChatAnswer
  const { container } = render(<ChatAnswerView answer={answer} question="x" />)
  expect(container.querySelector('.answer')?.firstElementChild?.textContent).toBe('Conclusión.')
  expect(container.querySelectorAll('tbody tr')).toHaveLength(6)
  expect(screen.getAllByText('No comparable: otra moneda')).toHaveLength(5)
  fireEvent.click(screen.getByRole('button', { name: 'Ver los 7 avisos' }))
  expect(container.querySelectorAll('tbody tr')).toHaveLength(7)
})
