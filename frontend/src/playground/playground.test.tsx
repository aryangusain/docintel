import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { AuthProvider } from '../auth/AuthProvider'
import { GENERIC_ERROR } from '../lib/api'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'
import type { PlaygroundResult, StageTrace } from './api'
import { compareRows } from './compare'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

const fetchMock = vi.fn<typeof fetch>()
const HOSTILE = '<img src=x onerror=alert(1)> **bold** [link](http://x)'

function chunk(filename: string, text: string, page: number | null = 1) {
  return {
    filename,
    page_number: page,
    section: page === null ? 'Intro' : page === 3 ? 'Caching' : null,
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

const table = () => screen.findByRole('table', { name: 'Retrieval comparison' })
// Chunk rows only: no header, no expanded detail rows.
const rows = (t: HTMLElement) =>
  within(t)
    .getAllByRole('row')
    .filter((r) => within(r).queryAllByRole('button', { name: /^Details for/ }).length > 0)
// Key, then the four rank cells: Semantic, Keyword, Hybrid, Reranked.
const ranks = (row: HTMLElement) => {
  const cells = within(row).getAllByRole('cell')
  return [cells[0], ...cells.slice(2)].map((c) => c.textContent)
}
const notes = () => screen.queryAllByRole('note').map((n) => n.textContent)

describe('playground', () => {
  it('has a nav entry', async () => {
    await runQuery()
    expect(screen.getByRole('link', { name: 'Playground' })).toHaveAttribute('href', '/playground')
  })

  it('shows each chunk once, with every stage rank in its own column', async () => {
    await runQuery()
    const t = await table()
    // c: keyword 1, hybrid 2, reranked 1. a: 1, 2, 1, 2. b: 2, absent, 3, 3.
    expect(rows(t).map(ranks)).toEqual([
      ['C1', '–', '1', '2', '1'],
      ['C2', '1', '2', '1', '2'],
      ['C3', '2', '–', '3', '3'],
    ])
    expect(rows(t)[1]).toHaveTextContent('manual.pdf')
    expect(rows(t)[1]).toHaveTextContent('p. 1')
    expect(rows(t)[2]).toHaveTextContent('notes.txt')
    expect(rows(t)[2]).toHaveTextContent('Intro') // section when there is no page
    expect(rows(t)[0]).toHaveTextContent('p. 3 · Caching') // both when both exist
    expect(screen.getByText('Ordered by reranked, then hybrid, then semantic, then keyword rank.'))
  })

  it('previews the start of each chunk on one line, whitespace collapsed', async () => {
    reply = () =>
      jsonResponse(
        result({
          chunks: {
            ...result().chunks,
            a: chunk('manual.pdf', '  Pump   service\n\n every\t37 days.  '),
          },
        }),
      )
    await runQuery()
    const t = await table()
    const preview = within(rows(t)[1]).getByText('Pump service every 37 days.', { selector: 'p' })
    expect(preview).toHaveClass('truncate', 'text-muted')
    expect(preview.textContent).toBe('Pump service every 37 days.') // exact, not normalized
  })

  it('takes ranks and scores from the response, never from list positions', async () => {
    reply = () =>
      jsonResponse(
        result({
          stages: trace({
            // Out of order and with gaps: the table must show what the API says.
            dense: { items: [item('b', 9, 0.8), item('a', 4, 0.9)] },
          }),
        }),
      )
    await runQuery()
    const t = await table()
    expect(rows(t).map(ranks)).toEqual([
      ['C1', '–', '1', '2', '1'],
      ['C2', '4', '2', '1', '2'],
      ['C3', '9', '–', '3', '3'],
    ])
    fireEvent.click(within(t).getByRole('button', { name: 'Details for C2' }))
    const details = within(t).getByText('Semantic score').closest('dl')!
    expect(details).toHaveTextContent('Semantic score0.900')
    expect(details).toHaveTextContent('Keyword score0.250')
    expect(details).toHaveTextContent('Hybrid score0.0325')
    expect(details).toHaveTextContent('Reranked score-1.50')
  })

  it('shows "–" for a chunk missing from a stage that ran, never 0', async () => {
    await runQuery()
    const t = await table()
    fireEvent.click(within(t).getByRole('button', { name: 'Details for C3' })) // b, no keyword hit
    expect(within(t).getByText('Keyword score').closest('div')).toHaveTextContent(
      'Keyword score– (not in this list)',
    )
    expect(
      within(t)
        .queryAllByRole('cell')
        .map((c) => c.textContent),
    ).not.toContain('0')
    expect(screen.getByText(/“–”: the stage ran but this chunk is not in its list/))
  })

  it('shows a failed reranker as Failed and never calls the hybrid order reranked', async () => {
    reply = () =>
      jsonResponse(
        result({
          stages: trace({
            // Failed rerank keeps the fused order, without scores.
            rerank: {
              status: 'failed',
              reason: 'busy',
              items: [item('a', 1, null), item('c', 2, null), item('b', 3, null)],
            },
          }),
          top_score: null,
        }),
      )
    await runQuery()
    const t = await table()
    expect(rows(t).map(ranks)).toEqual([
      ['C1', '1', '2', '1', 'Failed'],
      ['C2', '–', '1', '2', 'Failed'],
      ['C3', '2', '–', '3', 'Failed'],
    ])
    expect(notes()).toContain('Reranker busy: fused order kept. Nothing was reranked.')
    expect(screen.getByText('Ordered by hybrid, then semantic, then keyword rank.'))
    expect(screen.queryByText(/reranked rank|reranked\b.*then/)).not.toBeInTheDocument()
    expect(screen.queryByText(/are kept and reranked/)).not.toBeInTheDocument()
    expect(
      screen.getByText(
        'The hybrid list keeps only the top 15 candidates, so “–” under Hybrid does not always mean a poor match.',
      ),
    )
    fireEvent.click(within(t).getByRole('button', { name: 'Details for C1' }))
    expect(within(t).getByText('Reranked score').closest('div')).toHaveTextContent(
      'Reranked scoreFailed',
    )
    expect(screen.getByText('– (threshold -8.50)')).toBeInTheDocument()
  })

  it('shows reranking turned off as Off, in hybrid order', async () => {
    reply = () =>
      jsonResponse(
        result({
          stages: trace({
            // Skipped: the items are the fused order passed through, not a reranking.
            rerank: {
              status: 'skipped',
              items: [item('a', 1, 0.0325), item('c', 2, 0.0164), item('b', 3, 0.0161)],
            },
          }),
        }),
      )
    await runQuery()
    const t = await table()
    expect(rows(t).map(ranks)).toEqual([
      ['C1', '1', '2', '1', 'Off'],
      ['C2', '–', '1', '2', 'Off'],
      ['C3', '2', '–', '3', 'Off'],
    ])
    expect(notes()).toContain('Reranking was off for this run: nothing was reranked.')
    expect(screen.getByText('Ordered by hybrid, then semantic, then keyword rank.'))
  })

  it('shows keyword search turned off as Off under Keyword and Hybrid', async () => {
    reply = () =>
      jsonResponse(
        result({
          config: { ...result().config, use_keyword: false, use_rrf: false, rerank_candidates: 7 },
          stages: trace({
            keyword: { status: 'skipped', items: [] },
            fusion: { status: 'skipped', items: [item('a', 1, null), item('b', 2, null)] },
            rerank: { items: [item('b', 1, 1.5), item('a', 2, -2)] },
            dedup: { items: [item('b', 1, 1.5), item('a', 2, -2)] },
            final: { items: [item('b', 1, 1.5), item('a', 2, -2)] },
            budget: { items: [item('b', 1, 1.5)] },
          }),
        }),
      )
    await runQuery()
    const t = await table()
    expect(rows(t).map(ranks)).toEqual([
      ['C1', '2', 'Off', 'Off', '1'],
      ['C2', '1', 'Off', 'Off', '2'],
    ])
    expect(notes()).toContain('Keyword search was off for this run, so there is no hybrid list.')
    expect(screen.getByText('Ordered by reranked, then semantic rank.'))
    // The number comes from the response's settings, not a constant.
    expect(
      screen.getByText(
        'Only the top 7 semantic candidates are reranked, so “–” under Reranked does not always mean a poor match.',
      ),
    )
  })

  it('says how many hybrid candidates are reranked, from the response settings', async () => {
    reply = () => jsonResponse(result({ config: { ...result().config, rerank_candidates: 12 } }))
    await runQuery()
    await table()
    expect(
      screen.getByText(
        'Only the top 12 hybrid candidates are kept and reranked, so “–” under Hybrid or Reranked does not always mean a poor match.',
      ),
    )
  })

  it('marks in-context rows from the final context, even beyond the first 10 rows', async () => {
    const ids = Array.from({ length: 12 }, (_, i) => `x${String(i + 1).padStart(2, '0')}`)
    const ranked = ids.map((id, i) => item(id, i + 1, 1 - i / 100))
    reply = () =>
      jsonResponse(
        result({
          stages: trace({
            dense: { items: ranked },
            keyword: { items: [] },
            fusion: { items: ranked },
            rerank: { status: 'skipped', items: ranked },
            dedup: { items: ranked },
            final: { items: [item('x02', 1, null), item('x12', 2, null)] },
            budget: { items: [item('x12', 1, null)] }, // x02 dropped by the budget
          }),
          chunks: Object.fromEntries(ids.map((id) => [id, chunk(`${id}.txt`, `text ${id}`)])),
        }),
      )
    await runQuery()
    const t = await table()
    expect(rows(t)).toHaveLength(10)
    expect(rows(t)[0]).not.toHaveTextContent(/In context|Dropped/)
    expect(rows(t)[1]).toHaveTextContent('Dropped by budget')
    const final = screen.getByRole('region', { name: 'Final context' })
    const listed = within(final).getAllByRole('listitem')
    expect(listed[1]).toHaveTextContent('x12.txt')
    expect(listed[1]).toHaveTextContent('C12')
    expect(listed[1]).toHaveTextContent('In context')
    fireEvent.click(screen.getByRole('button', { name: 'Show all 12' }))
    expect(rows(t)).toHaveLength(12)
    expect(rows(t)[11]).toHaveTextContent('x12.txt')
    expect(rows(t)[11]).toHaveTextContent('In context')
    expect(rows(t).filter((r) => r.textContent?.includes('In context'))).toHaveLength(1)
    fireEvent.click(screen.getByRole('button', { name: 'Show top 10' }))
    expect(rows(t)).toHaveLength(10)
  })

  it('orders rows the same way whatever order the stages list them in', () => {
    const shuffled = result({
      stages: trace({
        dense: { items: [item('b', 2, 0.8), item('a', 1, 0.9)] },
        rerank: { items: [item('b', 3, -9), item('c', 1, 3.21), item('a', 2, -1.5)] },
      }),
    })
    const order = (r: PlaygroundResult) => compareRows(r).map((row) => [row.key, row.chunkId])
    expect(order(shuffled)).toEqual([
      ['C1', 'c'],
      ['C2', 'a'],
      ['C3', 'b'],
    ])
    expect(order(shuffled)).toEqual(order(result()))
    // Equal on every rank: the chunk id decides, so ties never swap between renders.
    const tied = result({
      stages: trace({
        dense: { items: [item('b', 1, 0.5), item('a', 1, 0.5)] },
        keyword: { items: [] },
        fusion: { status: 'skipped', items: [] },
        rerank: { status: 'skipped', items: [] },
        dedup: { items: [] },
        final: { items: [] },
        budget: { items: [] },
      }),
    })
    expect(order(tied)).toEqual([
      ['C1', 'a'],
      ['C2', 'b'],
    ])
  })

  it('keeps Advanced settings closed and says when they differ from the defaults', async () => {
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/playground']}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    )
    const details = (await screen.findByText('Advanced settings')).closest('details')!
    expect(details).not.toHaveAttribute('open')
    expect(screen.queryByText('Modified')).not.toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Reranking'))
    expect(screen.getByText('Modified')).toBeInTheDocument()
    fireEvent.click(screen.getByLabelText('Reranking'))
    expect(screen.queryByText('Modified')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('RRF k'), { target: { value: '30' } })
    expect(screen.getByText('Modified')).toBeInTheDocument()
  })

  it('opens Advanced settings and focuses an invalid field instead of sending', async () => {
    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/playground']}>
          <AppRoutes />
        </MemoryRouter>
      </AuthProvider>,
    )
    fireEvent.change(await screen.findByLabelText('Question'), { target: { value: 'q' } })
    const field = screen.getByLabelText('Rerank candidates')
    fireEvent.change(field, { target: { value: '31' } }) // the backend allows at most 30
    const details = screen.getByText('Advanced settings').closest('details')!
    expect(details).not.toHaveAttribute('open')
    fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
    expect(details).toHaveAttribute('open')
    expect(field).toHaveFocus()
    expect(field).toHaveAttribute('aria-invalid', 'true')
    expect(field).toHaveAccessibleDescription(
      'Enter a whole number from 1 to 30, or leave it empty for the default.',
    )
    expect(bodies).toHaveLength(0)
    fireEvent.change(field, { target: { value: '30' } })
    expect(field).not.toHaveAttribute('aria-invalid')
    fireEvent.click(screen.getByRole('button', { name: 'Run retrieval' }))
    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject({ retrieval: { rerank_candidates: 30 } })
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
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('expands a row with a named, focusable button to show the full text', async () => {
    await runQuery()
    const t = await table()
    const toggle = within(t).getByRole('button', { name: 'Details for C2' })
    toggle.focus()
    expect(toggle).toHaveFocus()
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle) // Enter and Space activate a native button
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const details = toggle.closest('tr')!.nextElementSibling as HTMLElement
    expect(
      within(details).getByText('Pump service every 37 days. More text follows here.', {
        selector: 'p',
      }),
    ).toBeInTheDocument()
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(within(t).queryByText('Semantic score')).not.toBeInTheDocument()
  })

  it('renders chunk text and filenames as text, never as HTML', async () => {
    await runQuery()
    const t = await table()
    const toggle = within(t).getByRole('button', { name: 'Details for C1' })
    fireEvent.click(toggle)
    expect(document.querySelector('main img, main b')).toBeNull()
    const details = toggle.closest('tr')!.nextElementSibling as HTMLElement
    expect(within(details).getByText(HOSTILE, { selector: 'p' })).toBeInTheDocument()
    // The one-line preview is plain text too.
    expect(within(toggle.closest('tr')!).getByText(HOSTILE, { selector: 'p' })).toHaveClass(
      'truncate',
    )
    expect(within(t).getAllByText(/<b>evil<\/b>\.docx/).length).toBeGreaterThan(0)
  })

  it('says the LLM would be called when layer 1 passes', async () => {
    await runQuery()
    const timing = await screen.findByRole('region', { name: 'Timing and abstention' })
    expect(timing).toHaveTextContent('Passes: the LLM would be called')
    expect(timing).not.toHaveTextContent('Would refuse')
  })

  it('shows the question the results belong to, as plain text', async () => {
    await runQuery('<b>pump</b> interval?')
    await table()
    expect(screen.getByText('<b>pump</b> interval?', { selector: 'p' })).toHaveTextContent(
      'Results for: <b>pump</b> interval?',
    )
    expect(document.querySelector('main b')).toBeNull()
  })

  it('clears the previous result when a new run starts, so a failure shows no old results', async () => {
    await runQuery('first question')
    await table()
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
    await waitFor(() => expect(screen.queryByRole('table')).not.toBeInTheDocument())
    expect(screen.queryByText(/Results for:/)).not.toBeInTheDocument()
    release()
    expect(await screen.findByRole('alert')).toHaveTextContent('Value error, bad combination')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.queryByText(/first question/, { selector: 'p' })).not.toBeInTheDocument()
  })
})
