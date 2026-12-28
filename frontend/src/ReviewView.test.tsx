// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { MappingOverview, ReviewQueue, Specification, Variant } from './api'
import { ReviewView } from './ReviewView'

const MODELS = [
  ['volkswagen-tiguan-allspace', 'Volkswagen Tiguan Allspace'],
  ['volkswagen-taos', 'Volkswagen Taos'],
  ['honda-accord', 'Honda Accord'],
  ['honda-cr-v', 'Honda CR-V'],
  ['ford-kuga', 'Ford Kuga'],
  ['volkswagen-vento-gli', 'Volkswagen Vento GLI'],
  ['toyota-rav4', 'Toyota RAV4'],
  ['volkswagen-passat', 'Volkswagen Passat'],
  ['ford-territory', 'Ford Territory'],
  ['chevrolet-captiva', 'Chevrolet Captiva'],
  ['chevrolet-tracker', 'Chevrolet Tracker'],
].map(([slug, name]) => ({ slug, name }))

const variant = (id: number, slug: string, year: number, trim: string, engine: string): Variant => ({
  id,
  model_slug: slug,
  model: MODELS.find((model) => model.slug === slug)!.name,
  generation: 'not stated',
  model_year: year,
  engine,
  transmission: 'DSG (7)',
  trim,
  market_code: 'AR',
})

const spec = (variant_id: number, value: string): Specification => ({
  id: variant_id * 10,
  version: 'v',
  variant_id,
  source_id: 1,
  spec_key: 'horsepower',
  label: 'Power',
  value,
  unit: 'CV',
  original_text: value,
  original_unit: null,
  page_number: 5,
  source_locator: 'row',
  source_excerpt: null,
  extraction_method: 'pdf_text',
  extraction_note: null,
  condition: null,
  review_status: 'unreviewed',
  reviewed_by: null,
  reviewed_at: null,
  review_reason: null,
  conflicts: [],
  individual_reasons: [],
  history: [],
})

// The same trim in two models, and one trim with two engines in the same model and year.
const QUEUE: ReviewQueue = {
  models: MODELS,
  variants: [
    variant(1, 'volkswagen-tiguan-allspace', 2018, 'Highline', '2.0, 220 CV'),
    variant(2, 'volkswagen-taos', 2023, 'Highline', '1.4, 150 CV'),
    variant(3, 'chevrolet-captiva', 2018, 'LTZ', '2.2 diesel, 184 CV'),
    variant(4, 'chevrolet-captiva', 2018, 'LTZ', '2.4, 167 CV'),
  ],
  sources: [
    {
      id: 1,
      title: 'Sheet',
      file_name: 'a.pdf',
      url: 'https://example.com/a.pdf',
      captured_at: '2026-12-25',
      publisher: 'Maker',
      market_code: 'AR',
      content_sha256: 'ab12cd34ef567890'.repeat(4),
      caveats: ['The generation is not stated.'],
    },
  ],
  specifications: [spec(1, '220 CV'), spec(2, '150 CV'), spec(3, '184 CV'), spec(4, '167 CV')],
  missing_fields: [],
}

const NO_MAPPINGS: MappingOverview = {
  claims_available: true,
  counts: [],
  mappings: [],
  quarantined: [],
}

const model = () => screen.getByLabelText<HTMLSelectElement>('Model')
const exact = () => screen.getByLabelText<HTMLSelectElement>('Exact variant')
const choose = (select: HTMLSelectElement, value: string) =>
  fireEvent.change(select, { target: { value } })
const articles = () => screen.queryAllByRole('article')

beforeEach(async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) =>
      Response.json(url.endsWith('/mappings') ? NO_MAPPINGS : QUEUE),
    ),
  )
  render(<ReviewView />)
  await screen.findByLabelText('Model')
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

test('offers all eleven models, also those with nothing to review', () => {
  expect([...model().options].slice(1).map((option) => option.value)).toEqual(
    MODELS.map(({ slug }) => slug),
  )
  expect(within(model()).getByText('Chevrolet Captiva (2 pending)')).toBeTruthy()
  choose(model(), 'ford-kuga')
  expect(articles()).toHaveLength(0)
  expect(exact().disabled).toBe(true)
  expect(screen.getByText(/nothing to review for this model yet/)).toBeTruthy()
})

test('a trim shared by two models is filtered by model', () => {
  choose(model(), 'volkswagen-taos')
  expect(articles()).toHaveLength(1)
  expect(within(articles()[0]).getAllByText(/150 CV/).length).toBeGreaterThan(0)
  expect(screen.queryByText('220 CV')).toBeNull()
})

test('variants with the same year and trim are told apart by engine', () => {
  choose(model(), 'chevrolet-captiva')
  const labels = [...exact().options].slice(1).map((option) => option.text)
  expect(new Set(labels).size).toBe(2)
  expect(labels[0]).toContain('2.2 diesel, 184 CV')
  choose(exact(), '4')
  expect(articles()).toHaveLength(1)
  expect(within(articles()[0]).getAllByRole('cell', { name: '167 CV' }).length).toBeGreaterThan(0)
})

test('changing the model forgets the variant of the previous one', () => {
  choose(model(), 'chevrolet-captiva')
  choose(exact(), '3')
  choose(model(), 'volkswagen-tiguan-allspace')
  expect(exact().value).toBe('')
  expect(articles()).toHaveLength(1)
})

test('shows where the source comes from', () => {
  choose(model(), 'volkswagen-taos')
  expect(screen.getByText(/Publisher Maker · Market AR · Captured 2026-12-25/)).toBeTruthy()
  expect(screen.getByText(/SHA-256 ab12cd34ef56…/)).toBeTruthy()
})
