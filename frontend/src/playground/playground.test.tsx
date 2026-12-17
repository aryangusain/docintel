import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { AuthProvider } from '../auth/AuthProvider'
import { GENERIC_ERROR } from '../lib/api'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'
import type { PlaygroundResult, StageTrace } from './api'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

const fetchMock = vi.fn<typeof fetch>()
const HOSTILE = '<img src=x onerror=alert(1)> **bold** [link](http://x)'

function chunk(filename: string, text: string, page: number | null = 1) {
  return {
    filename,
    page_number: page,
    section: page === null ? 'Intro' : null,
    text,
    token_count: 42,
  }
}

const item = (chunk_id: string, rank: number, score: number | null) => ({ chunk_id, rank, score })

function trace(overrides: Partial<Record<StageTrace['stage'], Partial<StageTrace>>> = {}) {
  const base: StageTrace[] = [
    { stage: 'dense', status: 'ok', ms: null, items: [item('a', 1, 0.9), item('b', 2, 0.8)] },
    { stage: 'keyword', status: 'ok', ms: null, items: [item('c', 1, 0.5), item('a', 2, 0.25)] },
    {
      stage: 'fusion',
      status: 'ok',
      ms: 0.2,
      items: [item('a', 1, 0.0325), item('c', 2, 0.0164), item('b', 3, 0.0161)],
    },
    {
      stage: 'rerank',
      status: 'ok',
      ms: 812,
      items: [item('c', 1, 3.21), item('a', 2, -1.5), item('b', 3, -9)],
    },
    { stage: 'dedup', status: 'ok', ms: 0.1, items: [item('c', 1, 3.21), item('a', 2, -1.5)] },
    { stage: 'final', status: 'ok', ms: 0, items: [item('c', 1, 3.21), item('a', 2, -1.5)] },
    { stage: 'budget', status: 'ok', ms: 0, items: [item('c', 1, 3.21)] },
  ]
  return base.map((s) => ({ ...s, ...overrides[s.stage] }))
}

function result(patch: Partial<PlaygroundResult> = {}): PlaygroundResult {
  return {
    config: {
      dense_candidates: 20,
      keyword_candidates: 20,
      rerank_candidates: 15,
      final_context_chunks: 5,
      rrf_k: 60,
      context_token_budget: 3000,
      use_keyword: true,
      use_rrf: true,
      use_rerank: true,
      use_dedup: true,
    },
    embed_ms: 12,
    search_ms: 80,
    total_ms: 910,
    stages: trace(),
    chunks: {
      a: chunk('manual.pdf', 'Pump service every 37 days. More text follows here.'),
      b: chunk('notes.txt', 'Unrelated notes.', null),
      c: chunk('<b>evil</b>.docx', HOSTILE, 3),
    },
    top_score: 3.21,
    threshold: -8.5,
    would_abstain: false,
    ...patch,
  }
}

let reply: () => Response
let bodies: Record<string, unknown>[]

beforeEach(() => {
  resetAuth(makeSession('user-1'))
  reply = () => jsonResponse(result())
  bodies = []
  fetchMock.mockImplementation(async (url, init) => {
    if (url === '/api/documents') return jsonResponse([])
    bodies.push(JSON.parse(String(init?.body)) as Record<string, unknown>)
    return reply()
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

async function runQuery(question = 'How often is the pump serviced?') {
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={['/playground']}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  )
  fireEvent.change(await screen.findByLabelText('Question'), { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
  await waitFor(() => expect(bodies).toHaveLength(1))
}

const column = (name: string) => screen.findByRole('region', { name })
const rows = (region: HTMLElement) => within(region).getAllByRole('row').slice(1) // no header

describe('playground', () => {
  it('has a nav entry', async () => {
    await runQuery()
    expect(screen.getByRole('link', { name: 'Playground' })).toHaveAttribute('href', '/playground')
  })

  it('renders the four columns with ranks, scores and shared chunk keys', async () => {
    await runQuery()
    const semantic = await column('Semantic')
    expect(rows(semantic).map((r) => r.textContent)).toEqual([
      expect.stringMatching(/^10\.900C1manual\.pdf p\. 1/),
      expect.stringMatching(/^20\.800C2notes\.txt Intro/),
    ])
    const keyword = await column('Keyword')
    expect(rows(keyword)[0]).toHaveTextContent(/^10\.500C3/)
    expect(rows(keyword)[1]).toHaveTextContent(/^20\.250C1/) // same chunk, same key
    const hybrid = await column('Hybrid (RRF)')
    expect(rows(hybrid)[0]).toHaveTextContent(/^10\.0325C1/)
    const reranked = await column('Reranked')
    expect(rows(reranked).map((r) => r.textContent?.slice(0, 7))).toEqual([
      '13.21C3',
      '2-1.50C',
      '3-9.00C',
    ])
  })

  it('shows rank movement in the hybrid and reranked columns', async () => {
    await runQuery()
    const hybrid = await column('Hybrid (RRF)')
    expect(rows(hybrid)[0]).toHaveTextContent('dense #1 · keyword #2')
    expect(rows(hybrid)[1]).toHaveTextContent('dense – · keyword #1')
    const reranked = await column('Reranked')
    expect(rows(reranked)[0]).toHaveTextContent('hybrid #2')
  })

  it('shows skipped stages and a failed rerank with its reason', async () => {
    reply = () =>
      jsonResponse(
        result({
          stages: trace({
            keyword: { status: 'skipped', items: [] },
            fusion: { status: 'skipped' },
            rerank: { status: 'failed', reason: 'busy', items: [item('a', 1, null)] },
          }),
          top_score: null,
        }),
      )
    await runQuery()
    expect(within(await column('Keyword')).getByText('Skipped')).toBeInTheDocument()
    expect(within(await column('Hybrid (RRF)')).getByText('Skipped')).toBeInTheDocument()
    const reranked = await column('Reranked')
    expect(within(reranked).getByRole('note')).toHaveTextContent('Reranker busy')
    expect(rows(reranked)[0]).toHaveTextContent(/^1–C1/)
    expect(screen.getByText('– (threshold -8.50)')).toBeInTheDocument()
  })

  it('shows the final context, timings and layer 1 result', async () => {
    reply = () => jsonResponse(result({ would_abstain: true, top_score: -9.1 }))
    await runQuery()
    const final = await screen.findByRole('region', { name: 'Final context' })
    const items = within(final).getAllByRole('listitem')
    expect(items[0]).toHaveTextContent('In context')
    expect(items[0]).toHaveTextContent('42 tokens')
    expect(items[1]).toHaveTextContent('Dropped by budget')
    const timing = screen.getByRole('region', { name: 'Timing and abstention' })
    expect(timing).toHaveTextContent('Rerank812 ms')
    expect(timing).toHaveTextContent('Total910 ms')
    expect(timing).toHaveTextContent('-9.10 (threshold -8.50)')
    expect(timing).toHaveTextContent('Would refuse without calling the LLM')
  })

  it('sends the overrides: empty numbers omitted, RRF off without keyword', async () => {
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/playground']}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    )
    fireEvent.change(await screen.findByLabelText('Question'), { target: { value: 'q' } })
    fireEvent.change(screen.getByLabelText('Final chunks'), { target: { value: '3' } })
    fireEvent.click(screen.getByLabelText('Keyword search'))
    fireEvent.click(screen.getByLabelText('Reranking'))
    expect(screen.getByLabelText('RRF fusion')).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toEqual({
      question: 'q',
      retrieval: {
        final_context_chunks: 3,
        use_keyword: false,
        use_rrf: false,
        use_rerank: false,
        use_dedup: true,
      },
    })
  })

  it('shows a 422 message as returned', async () => {
    reply = () =>
      jsonResponse(
        { detail: [{ loc: ['body', 'retrieval'], msg: 'Value error, bad combination' }] },
        422,
      )
    await runQuery()
    expect(await screen.findByRole('alert')).toHaveTextContent('Value error, bad combination')
  })

  it('announces a failed run and never says results are ready after it', async () => {
    reply = () => jsonResponse({ detail: [{ msg: 'Value error, bad combination' }] }, 422)
    await runQuery()
    expect(await screen.findByRole('alert')).toHaveTextContent('Value error, bad combination')
    const status = screen.getByText(
      (_, el) => el?.getAttribute('role') === 'status' && el.tagName === 'P',
    )
    expect(status).toHaveTextContent(/^$/)
    expect(screen.queryByText('Retrieval results ready.')).not.toBeInTheDocument()
  })

  it('announces running and then ready, as one status line', async () => {
    let release!: () => void
    const pending = new Promise<void>((resolve) => (release = resolve))
    const original = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url, init) => {
      if (url !== '/api/documents') await pending
      return original(url, init)
    })
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/playground']}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    )
    fireEvent.change(await screen.findByLabelText('Question'), { target: { value: 'q' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
    expect(await screen.findByText('Running retrieval…')).toHaveAttribute('role', 'status')
    release()
    expect(await screen.findByText('Retrieval results ready.')).toHaveAttribute('role', 'status')
  })

  it('has a skip link that moves focus to the main content', async () => {
    await runQuery()
    const skip = screen.getByRole('link', { name: 'Skip to content' })
    expect(skip).toHaveAttribute('href', '#main')
    expect(skip).toHaveClass('sr-only', 'focus-visible:not-sr-only') // shown on keyboard focus
    fireEvent.click(skip)
    expect(screen.getByRole('main')).toHaveFocus()
  })

  it('rejects a response of the wrong shape', async () => {
    const bad = result()
    bad.stages[0].items.push(item('ghost', 3, 0.1)) // an id with no chunk
    reply = () => jsonResponse(bad)
    await runQuery()
    expect(await screen.findByRole('alert')).toHaveTextContent(GENERIC_ERROR)
    expect(screen.queryByRole('region', { name: 'Semantic' })).not.toBeInTheDocument()
  })

  it('expands a row with a focusable button to show the full text', async () => {
    await runQuery()
    const semantic = await column('Semantic')
    const toggle = within(semantic).getAllByRole('button')[0]
    toggle.focus()
    expect(toggle).toHaveFocus()
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle) // Enter and Space activate a native button
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(
      within(semantic).getByText('Pump service every 37 days. More text follows here.', {
        selector: 'p',
      }),
    ).toBeInTheDocument()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
  })

  it('renders chunk text and filenames as text, never as HTML', async () => {
    await runQuery()
    const keyword = await column('Keyword')
    fireEvent.click(within(keyword).getAllByRole('button')[0])
    expect(document.querySelector('main img, main b')).toBeNull()
    expect(within(keyword).getByText(HOSTILE, { selector: 'p' })).toBeInTheDocument()
    expect(within(keyword).getAllByText(/<b>evil<\/b>\.docx/).length).toBeGreaterThan(0)
  })

  it('says the LLM would be called when layer 1 passes', async () => {
    await runQuery()
    const timing = await screen.findByRole('region', { name: 'Timing and abstention' })
    expect(timing).toHaveTextContent('Passes: the LLM would be called')
    expect(timing).not.toHaveTextContent('Would refuse')
  })

  it('shows the question the results belong to, as plain text', async () => {
    await runQuery('<b>pump</b> interval?')
    await column('Semantic')
    expect(screen.getByText('<b>pump</b> interval?', { selector: 'p' })).toHaveTextContent(
      'Results for: <b>pump</b> interval?',
    )
    expect(document.querySelector('main b')).toBeNull()
  })

  it('clears the previous result when a new run starts, so a failure shows no old results', async () => {
    await runQuery('first question')
    await column('Semantic')
    let release!: () => void
    reply = () => jsonResponse({ detail: [{ msg: 'Value error, bad combination' }] }, 422)
    const pending = new Promise<void>((resolve) => (release = resolve))
    const original = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url, init) => {
      if (url !== '/api/documents') await pending
      return original(url, init)
    })
    fireEvent.change(screen.getByLabelText('Question'), { target: { value: 'second question' } })
    fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
    // While the second run is in flight, the first run's results are already gone.
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Semantic' })).not.toBeInTheDocument(),
    )
    expect(screen.queryByText(/Results for:/)).not.toBeInTheDocument()
    release()
    expect(await screen.findByRole('alert')).toHaveTextContent('Value error, bad combination')
    expect(screen.queryByRole('region', { name: 'Semantic' })).not.toBeInTheDocument()
    expect(screen.queryByText(/first question/, { selector: 'p' })).not.toBeInTheDocument()
  })
})
