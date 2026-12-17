import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { AuthProvider } from '../auth/AuthProvider'
import { LoginPage } from '../auth/LoginPage'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { githubUrl } from '../lib/env'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'
import answerPy from '../../../backend/app/generation/answer.py?raw'
import { EXAMPLE_CHUNKS, EXAMPLE_RRF_K, EXAMPLE_STAGES, REFUSAL_ANSWER } from './examples'
import type { StageName } from '../playground/api'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

function renderAt(path: string) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[path]}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  )
}

beforeEach(() =>
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => jsonResponse([])),
  ),
)

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

describe('landing page', () => {
  it('offers Log in and Create account when signed out', async () => {
    resetAuth(null)
    renderAt('/')
    expect(
      screen.getByRole('heading', { level: 1, name: 'Ask your documents. Check every answer.' }),
    ).toBeInTheDocument()
    const logIns = await screen.findAllByRole('link', { name: 'Log in' })
    expect(logIns).toHaveLength(2) // header and the final call to action
    logIns.forEach((link) => expect(link).toHaveAttribute('href', '/login'))
    const signUps = screen.getAllByRole('link', { name: 'Create account' })
    expect(signUps).toHaveLength(3) // header, hero and the final call to action
    signUps.forEach((link) => expect(link).toHaveAttribute('href', '/login?mode=signup'))
    expect(screen.queryByRole('link', { name: 'Open DocIntel' })).not.toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
  })

  it('offers Open DocIntel instead when signed in', async () => {
    resetAuth(makeSession())
    renderAt('/')
    const open = await screen.findAllByRole('link', { name: 'Open DocIntel' })
    expect(open).toHaveLength(3) // header, hero and the final call to action
    open.forEach((link) => expect(link).toHaveAttribute('href', '/documents'))
    expect(screen.queryByRole('link', { name: 'Log in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Create account' })).not.toBeInTheDocument()
  })

  it('shows neither set of buttons while the session loads', () => {
    resetAuth(makeSession())
    renderAt('/') // INITIAL_SESSION has not arrived yet
    expect(screen.queryByRole('link', { name: 'Log in' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Create account' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open DocIntel' })).not.toBeInTheDocument()
  })

  it('opens the login page in sign-up mode from Create account', async () => {
    resetAuth(null)
    renderAt('/')
    fireEvent.click((await screen.findAllByRole('link', { name: 'Create account' }))[0])
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Create an account' }),
    ).toBeInTheDocument()
  })

  it('shows the GitHub link only for an https VITE_GITHUB_URL', async () => {
    resetAuth(null)
    vi.stubEnv('VITE_GITHUB_URL', 'https://github.com/example/docintel')
    const { unmount } = renderAt('/')
    expect(await screen.findByRole('link', { name: 'GitHub' })).toHaveAttribute(
      'href',
      'https://github.com/example/docintel',
    )
    unmount()
    vi.stubEnv('VITE_GITHUB_URL', '')
    renderAt('/')
    await screen.findAllByRole('link', { name: 'Log in' })
    expect(screen.queryByRole('link', { name: 'GitHub' })).not.toBeInTheDocument()
  })

  it('accepts only https repository URLs', () => {
    expect(githubUrl({ VITE_GITHUB_URL: 'https://github.com/a/b' })).toBe('https://github.com/a/b')
    expect(githubUrl({ VITE_GITHUB_URL: 'javascript:alert(1)' })).toBeNull()
    expect(githubUrl({ VITE_GITHUB_URL: 'http://github.com/a/b' })).toBeNull()
    expect(githubUrl({})).toBeNull()
  })
})

describe('example answer', () => {
  it('starts open, labelled Example, and [1] toggles the passage', () => {
    render(<ExampleAnswer />)
    expect(screen.getByRole('figure', { name: 'Example' })).toBeInTheDocument()
    const cite = screen.getByRole('button', { name: 'Source 1: pump-manual.pdf, page 12' })
    expect(cite).toHaveTextContent('[1]')
    expect(cite).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText(/manufacturer warrants the pump/)).toBeInTheDocument()

    fireEvent.click(cite)
    expect(cite).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText(/manufacturer warrants the pump/)).not.toBeInTheDocument()

    fireEvent.click(cite)
    expect(screen.getByText(/manufacturer warrants the pump/)).toBeInTheDocument()
  })

  it('is the same component on the login page', () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    )
    expect(screen.getByRole('figure', { name: 'Example' })).toBeInTheDocument()
  })
})

describe('landing sections', () => {
  const section = (name: string) => screen.getByRole('region', { name })

  async function renderSignedOut() {
    resetAuth(null)
    renderAt('/')
    await screen.findAllByRole('link', { name: 'Log in' })
  }

  it('numbers the steps and keeps their icons', async () => {
    await renderSignedOut()
    const steps = within(section('How it works')).getAllByRole('listitem')
    expect(steps.map((li) => li.querySelector('h3')!.textContent)).toEqual([
      'Upload a file',
      'Ask a question',
      'Open the source and check it',
    ])
    steps.forEach((li, i) => {
      expect(li).toHaveTextContent(new RegExp(`^${i + 1}`))
      expect(li.querySelectorAll('svg[aria-hidden="true"]')).toHaveLength(1)
    })
  })

  it('labels every preview "Example"', async () => {
    await renderSignedOut()
    const figures = screen.getAllByRole('figure')
    expect(figures).toHaveLength(3) // the answer, the refusal and the ranking table
    figures.forEach((f) => expect(f).toHaveAccessibleName('Example'))
    // The answer and refusal frames keep the surface panel.
    const panels = figures.map((f) => f.querySelector('.rounded-lg')!)
    expect(panels.map((p) => p.classList.contains('bg-surface'))).toEqual([true, true, false])
  })

  it("shows the backend's refusal word for word, with no citation and no evidence colour", async () => {
    await renderSignedOut()
    const backend = /NO_CONTEXT_ANSWER = "([^"]+)"/.exec(answerPy)?.[1]
    expect(backend).toBeTruthy()
    expect(REFUSAL_ANSWER).toBe(backend)
    const refusal = section('When the answer isn’t there'.replace('’', "'"))
    expect(refusal).toHaveTextContent('DocIntel is designed to say so instead of guessing.')
    const figure = within(refusal).getByRole('figure')
    expect(within(figure).getByText(backend!)).toBeInTheDocument()
    expect(within(figure).queryByRole('button')).not.toBeInTheDocument()
    expect(figure.textContent).not.toMatch(/\[\d+\]/)
    expect(figure.querySelector('[class*="evidence"]')).toBeNull()
  })

  it('shows the example ranking with the question, ranks and the reranking line', async () => {
    await renderSignedOut()
    const ranking = section('See how each stage ranks passages')
    expect(ranking).toHaveTextContent('Question: How often should the pump filter be replaced?')
    const table = within(ranking).getByRole('table')
    expect(
      within(table)
        .getAllByRole('columnheader')
        .map((th) => th.textContent),
    ).toEqual(['Chunk', 'Source', 'Semantic', 'Keyword', 'Hybrid', 'Reranked'])
    const rows = within(table)
      .getAllByRole('row')
      .slice(1)
      .map((tr) =>
        within(tr)
          .getAllByRole('cell')
          .slice(2)
          .map((td) => td.textContent),
      )
    expect(rows).toEqual([
      ['2', '1', '1', '1'],
      ['1', '–', '4', '2'],
      ['3', '2', '2', '3'],
      ['4', '3', '3', '4'],
    ])
    expect(ranking).toHaveTextContent(
      'Here, reranking moves a passage that keyword search missed from 4th to 2nd.',
    )
  })

  it('keeps the example rows expandable, with full text and scores', async () => {
    await renderSignedOut()
    const table = within(section('See how each stage ranks passages')).getByRole('table')
    const toggle = within(table).getByRole('button', { name: 'Details for C2' })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const details = toggle.closest('tr')!.nextElementSibling as HTMLElement
    expect(within(details).getByText(EXAMPLE_CHUNKS.cartridge.text)).toBeInTheDocument()
    expect(details).toHaveTextContent('Keyword score– (not in this list)')
    expect(details).toHaveTextContent('Hybrid score0.0164')
    // Band (surface) > frame (bg) > expanded panel (surface): each layer differs from its parent.
    const frame = within(table.closest('figure')!).getByRole('table').closest('.rounded-lg')!
    expect(frame).toHaveClass('bg-bg')
    expect(frame.closest('section')).toHaveClass('bg-surface')
    expect(details.querySelector('.bg-surface')).not.toBeNull()
  })

  it('makes no API request, even when a row is opened', async () => {
    await renderSignedOut()
    fireEvent.click(screen.getByRole('button', { name: 'Details for C1' }))
    expect(fetch).not.toHaveBeenCalled()
  })

  it('lists what the evaluation measures, with an icon per group and no results', async () => {
    await renderSignedOut()
    const measures = section('What the evaluation measures')
    const groups = within(measures).getAllByRole('heading', { level: 3 })
    expect(groups.map((h) => h.textContent)).toEqual(['Retrieval', 'Answers', 'Latency'])
    groups.forEach((h) => expect(h.querySelectorAll('svg[aria-hidden="true"]')).toHaveLength(1))
    expect(measures).toHaveTextContent('Local, not official')
    // Exactly what the Evaluation page shows: nothing invented.
    expect(
      within(measures)
        .getAllByRole('listitem')
        .map((li) => li.textContent),
    ).toEqual([
      'Recall@1, @3 and @5',
      'Precision@1, @3 and @5',
      'MRR',
      'For each pipeline stage added, from semantic search alone to the full pipeline, and by question category.',
      'Correct, partial and incorrect answers',
      'Correct, wrong and missed refusals',
      'Faithfulness: claims supported by the cited passages',
      'Citation accuracy',
      'P50 and P95 for each stage, from embedding to the full answer',
      'End to end, excluding auth, quota and network',
      'Indexing throughput: documents, pages and chunks per second',
    ])
    // Metric names may carry digits (Recall@5, P95); nothing else may.
    const text = measures.textContent!.replace(/@\d/g, '').replace(/P(50|95)/g, '')
    expect(text).not.toMatch(/\d/)
    expect(text).not.toMatch(/%/)
  })

  it('keeps the privacy wording, the Gemini notice and the file limits', async () => {
    await renderSignedOut()
    const know = section('Good to know')
    expect(know).toHaveTextContent(
      'Text inside your files is treated as data, not as instructions.',
    )
    expect(know).toHaveTextContent("sent to Google's Gemini API")
    expect(know).toHaveTextContent('do not upload confidential files')
    expect(know).toHaveTextContent('PDF, DOCX and TXT files up to 5 MB.')
    expect(know).toHaveTextContent('PDFs up to 50 pages.')
  })

  it('ends with a call to action for signed-out and signed-in visitors', async () => {
    await renderSignedOut()
    const end = section('Try it on your own files')
    expect(within(end).getByRole('link', { name: 'Create account' })).toHaveAttribute(
      'href',
      '/login?mode=signup',
    )
    expect(within(end).getByRole('link', { name: 'Log in' })).toHaveAttribute('href', '/login')
  })

  it('offers Open DocIntel at the end when signed in', async () => {
    resetAuth(makeSession())
    renderAt('/')
    await screen.findAllByRole('link', { name: 'Open DocIntel' })
    const end = section('Try it on your own files')
    expect(within(end).getByRole('link', { name: 'Open DocIntel' })).toHaveAttribute(
      'href',
      '/documents',
    )
    expect(within(end).queryByRole('link', { name: 'Create account' })).not.toBeInTheDocument()
  })
})

describe('example ranking data', () => {
  const stage = (name: StageName) => EXAMPLE_STAGES.find((s) => s.stage === name)!
  const rankOf = (name: StageName, id: string) =>
    stage(name).items.find((i) => i.chunk_id === id)?.rank

  it('has hybrid scores and ranks that are RRF with k = 60 of the two searches', () => {
    expect(EXAMPLE_RRF_K).toBe(60)
    const ids = Object.keys(EXAMPLE_CHUNKS)
    const expected = ids.map((id) => {
      const score = (['dense', 'keyword'] as const)
        .map((s) => rankOf(s, id))
        .reduce<number>((sum, r) => sum + (r === undefined ? 0 : 1 / (EXAMPLE_RRF_K + r)), 0)
      return { id, score }
    })
    expected.sort((a, b) => b.score - a.score)
    const fusion = stage('fusion').items
    expect(fusion.map((i) => i.chunk_id)).toEqual(expected.map((e) => e.id))
    fusion.forEach((item, i) => {
      expect(item.rank).toBe(i + 1)
      expect(item.score).toBeCloseTo(expected[i].score, 6)
    })
  })

  it('orders every other score the same way as its ranks', () => {
    for (const name of ['dense', 'keyword', 'rerank'] as const) {
      const items = [...stage(name).items].sort((a, b) => a.rank - b.rank)
      items.forEach((item, i) => expect(item.rank).toBe(i + 1))
      const scores = items.map((i) => i.score!)
      expect(scores).toEqual([...scores].sort((a, b) => b - a))
    }
  })

  it('has passages that fit the question: keyword search misses only the reworded one', () => {
    // Terms of the question as Postgres English search keeps them (stop words dropped, stemmed).
    const terms = ['often', 'pump', 'filter', 'replac']
    const hits = (id: string) =>
      terms.some((t) => EXAMPLE_CHUNKS[id].text.toLowerCase().includes(t))
    expect(hits('cartridge')).toBe(false)
    expect(rankOf('keyword', 'cartridge')).toBeUndefined()
    for (const id of ['replace', 'housing', 'warranty']) {
      expect(hits(id)).toBe(true)
      expect(rankOf('keyword', id)).toBeDefined()
    }
  })
})
