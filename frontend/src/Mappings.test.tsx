// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { Mapping, MappingOverview, ReviewQueue, Specification } from './api'
import { ReviewView } from './ReviewView'

const spec = (id: number, label: string, change: Partial<Specification> = {}): Specification => ({
  id,
  version: `v${id}`,
  variant_id: 1,
  source_id: 1,
  spec_key: label.toLowerCase(),
  label,
  value: `${id} mm`,
  unit: 'mm',
  original_text: String(id),
  original_unit: 'mm',
  page_number: 2,
  source_locator: `row '${label}'`,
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
  ...change,
})

const mapping = (id: string, trim: string, year: number, change: Partial<Mapping> = {}): Mapping => ({
  id,
  version: `m-${id}`,
  status: 'pending',
  model_slug: 'ford-kuga',
  model: 'Ford Kuga',
  model_year: year,
  trim,
  engine: '2.0, 240 CV',
  transmission: 'AT',
  confidence: 'low',
  needs_evidence: false,
  rationale: 'A launch article names the year.',
  uncertainties: ['Only one source.'],
  evidence: [
    {
      stance: 'supports',
      url: 'https://example.com/launch',
      title: 'Launch article',
      publisher: 'Press',
      published: '2016-12-20',
      access: 'read',
      quote: `Kuga ${year}`,
      note: null,
    },
  ],
  source: {
    title: 'Kuga sheet',
    publisher: 'Ford',
    url: 'https://example.com/kuga.pdf',
    published: '2016-12-15',
    published_basis: 'creation date in the PDF',
    market_basis: 'Argentine article',
    content_sha256: 'ab12cd34ef567890'.repeat(4),
    has_local_copy: true,
    caveats: [],
  },
  claims: [
    {
      spec_key: 'horsepower',
      label: 'Power',
      value: '240 CV',
      original_text: '240',
      original_unit: 'CV',
      page_number: 1,
      source_locator: 'row',
      extraction_method: 'pdf_text',
      note: null,
      held_because: null,
    },
  ],
  dependents: { pending: 0, verified: 0, rejected: 0 },
  history: [],
  ...change,
})

let queue: ReviewQueue
let overview: MappingOverview
let posts: { url: string; body: Record<string, unknown> }[]
let answer: () => Response
const confirm = vi.fn(() => true)

beforeEach(async () => {
  queue = {
    models: [{ slug: 'ford-kuga', name: 'Ford Kuga' }],
    variants: [
      {
        id: 1,
        model_slug: 'ford-kuga',
        model: 'Ford Kuga',
        generation: 'not stated',
        model_year: 2017,
        engine: '2.0',
        transmission: 'AT',
        trim: 'SEL',
        market_code: 'AR',
      },
    ],
    sources: [
      {
        id: 1,
        title: 'Kuga sheet',
        file_name: 'kuga.pdf',
        url: 'https://example.com/kuga.pdf',
        captured_at: '2026-12-25',
        publisher: 'Ford',
        market_code: 'AR',
        content_sha256: 'ab12cd34ef567890'.repeat(4),
        caveats: [],
      },
    ],
    specifications: [
      spec(10, 'Length'),
      spec(11, 'Height'),
      spec(12, 'Torque', { unit: 'Nm', original_unit: 'kgfm', value: '12 Nm' }),
      spec(13, 'Width', {
        individual_reasons: ['It has a note to read.'],
        extraction_note: 'Ask about mirrors.',
        condition: 'sin espejos',
      }),
      spec(14, 'Seats', { individual_reasons: ['Another claim gives a different value.'] }),
    ],
    missing_fields: [],
  }
  overview = {
    claims_available: true,
    counts: [
      {
        slug: 'ford-kuga',
        model: 'Ford Kuga',
        imported: 9,
        pending: 5,
        verified: 3,
        rejected: 1,
        quarantined: 26,
      },
    ],
    mappings: [
      mapping('sel', 'SEL', 2017),
      mapping('titanium', 'TITANIUM', 2017, { needs_evidence: true }),
      mapping('awd', 'SEL AWD', 2017, {
        status: 'approved',
        dependents: { pending: 2, verified: 0, rejected: 0 },
      }),
    ],
    quarantined: [],
  }
  posts = []
  answer = () => Response.json({ verified: 1, repeated: false, effect: '13 claims imported' })
  confirm.mockClear().mockReturnValue(true)
  vi.stubGlobal('confirm', confirm)
  // jsdom has no modal dialogs.
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  sessionStorage.setItem('reviewer-token', 'secret')
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST') {
        posts.push({ url, body: JSON.parse(String(init.body)) })
        return answer()
      }
      if (url.endsWith('/reviewer')) return Response.json({ name: 'Ana' })
      return Response.json(url.endsWith('/mappings') ? overview : queue)
    }),
  )
  render(<ReviewView />)
  await screen.findByText('Ana')
  await screen.findByText(/9 values imported/)
})

afterEach(() => {
  cleanup()
  sessionStorage.clear()
  vi.unstubAllGlobals()
})

const button = (name: string | RegExp) => screen.getByRole<HTMLButtonElement>('button', { name })
const box = (name: RegExp) => screen.getByRole<HTMLInputElement>('checkbox', { name })
const type = (element: HTMLElement, value: string) =>
  fireEvent.change(element, { target: { value } })
const openMappings = () => fireEvent.click(button(/Source mappings/))
const card = (name: string) => within(screen.getByRole('region', { name }))

test('shows imported, pending, verified and quarantined counts', () => {
  const text = screen.getByText(/9 values imported/).textContent
  expect(text).toBe('9 values imported: 5 pending, 3 verified, 1 rejected. 26 quarantined.')
})

// --- Verifying several values

test('nothing is selected at first, and doubtful values cannot be', () => {
  expect(button(/Compare and verify selected/).disabled).toBe(true)
  expect(screen.queryByRole('button', { name: /select all/i })).toBeNull()
  expect(box(/Select Length/).checked).toBe(false)
  expect(box(/Select Width/).disabled).toBe(true)
  expect(box(/Select Seats/).disabled).toBe(true)
  expect(screen.getByText(/Decide on its own: It has a note/)).toBeTruthy()
  // What customers will see, apart from what only reviewers see.
  expect(screen.getByText('Shown with: sin espejos')).toBeTruthy()
  expect(screen.getByText('Internal note: Ask about mirrors.')).toBeTruthy()
})

test('a batch is compared, confirmed and sent with only the selected values', async () => {
  fireEvent.click(box(/Select Length/))
  fireEvent.click(box(/Select Torque/))
  fireEvent.click(button('Compare and verify selected (2)'))
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText('Verify 2 values of Ford Kuga 2017 SEL')).toBeTruthy()
  expect(dialog.getByText('kgfm → Nm')).toBeTruthy()
  expect(dialog.getAllByRole('link', { name: 'Page 2' })).toHaveLength(2)
  expect(dialog.getAllByText(/Ford · SHA-256 ab12cd34ef56…/)).toHaveLength(2)
  const verify = dialog.getByRole<HTMLButtonElement>('button', { name: 'Verify 2' })
  expect(verify.disabled).toBe(true)
  fireEvent.click(dialog.getByRole('checkbox'))
  expect(posts).toEqual([])
  fireEvent.click(verify)
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(posts).toHaveLength(1)
  expect(posts[0].url).toBe('/api/v1/review-batches')
  expect(posts[0].body).toMatchObject({
    variant_id: 1,
    claims: [
      { id: 10, version: 'v10' },
      { id: 12, version: 'v12' },
    ],
  })
  await waitFor(() => expect(button(/Compare and verify selected \(0\)/)).toBeTruthy())
})

test('a refused batch stays open, says why, and is sent again with the same key', async () => {
  answer = () => Response.json({ detail: 'Length: it changed.' }, { status: 409 })
  fireEvent.click(box(/Select Length/))
  fireEvent.click(button(/Compare and verify/))
  const dialog = within(screen.getByRole('dialog'))
  fireEvent.click(dialog.getByRole('checkbox'))
  fireEvent.click(dialog.getByRole('button', { name: 'Verify 1' }))
  expect((await dialog.findByRole('alert')).textContent).toBe('Length: it changed.')
  fireEvent.click(dialog.getByRole('button', { name: 'Verify 1' }))
  await waitFor(() => expect(posts).toHaveLength(2))
  expect(posts[0].body.key).toBe(posts[1].body.key)
})

test('cancelling verifies nothing', () => {
  fireEvent.click(box(/Select Length/))
  fireEvent.click(button(/Compare and verify/))
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
  expect(screen.queryByRole('dialog')).toBeNull()
  expect(posts).toEqual([])
})

test('a selection does not survive a change of the claim', async () => {
  fireEvent.click(box(/Select Length/))
  queue.specifications[0] = spec(10, 'Length', { version: 'other' }) // the id was used again
  fireEvent.click(button('Reject Height, 11 mm')) // reloads
  await waitFor(() => expect(box(/Select Length/).checked).toBe(false))
})

// --- Source mappings

test('groups the mappings by sheet and shows the evidence', () => {
  openMappings()
  expect(button('Source mappings (2 pending)')).toBeTruthy()
  const sheet = within(screen.getByRole('article', { name: 'Ford Kuga, Kuga sheet' }))
  expect(sheet.getAllByRole('region')).toHaveLength(3)
  expect(sheet.getByRole('link', { name: 'Original source' }).getAttribute('href')).toBe(
    'https://example.com/kuga.pdf',
  )
  expect(sheet.getByRole('link', { name: 'Local copy' }).getAttribute('href')).toBe(
    '/api/v1/mappings/sel/file',
  )
  const sel = card('Ford Kuga 2017 SEL')
  expect(sel.getByText('Kuga 2017')).toBeTruthy()
  expect(sel.getByText('Only one source.')).toBeTruthy()
})

test('approving asks first and says that nothing is verified', async () => {
  openMappings()
  confirm.mockReturnValueOnce(false)
  fireEvent.click(button('Approve Ford Kuga 2017 SEL'))
  expect(posts).toEqual([])
  fireEvent.click(button('Approve Ford Kuga 2017 SEL'))
  await screen.findByText('Saved: 13 claims imported.')
  expect(confirm).toHaveBeenLastCalledWith(expect.stringContaining('None will be verified'))
  expect(posts).toHaveLength(1)
  expect(posts[0]).toMatchObject({
    url: '/api/v1/mappings/sel/decisions',
    body: { decision: 'approved', version: 'm-sel' },
  })
})

test('a year that nothing states needs evidence from the reviewer', async () => {
  openMappings()
  const titanium = card('Ford Kuga 2017 TITANIUM')
  expect(titanium.getByText(/Nothing that could be read states this year/)).toBeTruthy()
  const approve = button('Approve Ford Kuga 2017 TITANIUM')
  expect(approve.disabled).toBe(true)
  type(titanium.getByLabelText('Address'), 'https://example.com/ford')
  expect(approve.disabled).toBe(true)
  type(titanium.getByLabelText('Exact words, with the year'), 'Kuga MY 2017')
  expect(approve.disabled).toBe(false)
  fireEvent.click(approve)
  await titanium.findByText(/Saved/)
  expect(posts[0].body).toMatchObject({
    evidence_url: 'https://example.com/ford',
    evidence_quote: 'Kuga MY 2017',
  })
})

test('reversing needs a reason and shows a refusal', async () => {
  openMappings()
  const awd = card('Ford Kuga 2017 SEL AWD')
  const reverse = button('Reverse Ford Kuga 2017 SEL AWD')
  expect(reverse.disabled).toBe(true)
  type(awd.getByLabelText('Reason (required)'), 'wrong sheet')
  answer = () => Response.json({ detail: 'Reopen them first: Power.' }, { status: 409 })
  fireEvent.click(reverse)
  expect((await awd.findByRole('alert')).textContent).toBe('Reopen them first: Power.')
  expect(confirm).toHaveBeenCalledWith(expect.stringContaining('2 pending values leave'))
  expect(posts[0].body).toMatchObject({ decision: 'reversed', reason: 'wrong sheet' })
})

test('without signing in nothing can be decided', () => {
  fireEvent.click(button('Sign out'))
  expect(screen.queryByRole('checkbox')).toBeNull()
  openMappings()
  expect(screen.queryByRole('button', { name: /Approve/ })).toBeNull()
  expect(screen.getAllByText('Sign in to decide.')).toHaveLength(3)
})
