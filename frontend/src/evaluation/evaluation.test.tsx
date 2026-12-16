import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AppRoutes } from '../App'
import { AuthProvider } from '../auth/AuthProvider'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))
// Charts are not tested in jsdom (no layout); the tables carry every number.
vi.mock('./MetricChart', () => ({ MetricChart: () => null }))

const fetchMock = vi.fn<typeof fetch>()

const row = (base: number) => ({
  n: 31,
  recall_at_1: base,
  recall_at_3: base + 0.1,
  recall_at_5: base + 0.2,
  precision_at_1: base + 0.01,
  precision_at_3: base + 0.02,
  precision_at_5: base + 0.03,
  mrr: base + 0.05,
})

function retrievalRun(id = 'r1', patch: Record<string, unknown> = {}) {
  return {
    id,
    kind: 'retrieval',
    environment: 'local',
    question_count: 31,
    created_at: '2026-12-15T10:20:00Z',
    git_sha: 'abcdef1234567',
    llm_model: null,
    strategy: 'ablations',
    dataset_version: 'aaaa1111bbbb2222',
    finished_at: '2026-12-15T10:30:00Z',
    config: {
      git_dirty: true,
      embedding_model: 'embed-model',
      reranker_model: 'rerank-model',
      defaults: { abstain_score_threshold: -7.25 },
    },
    metrics: {
      '+dedup': { overall: row(0.413), by_category: { tables_numbers: row(0.271) } },
      dense: { overall: row(0.111), by_category: { tables_numbers: row(0.122) } },
    },
    per_query: [],
    ...patch,
  }
}

function answerRun(id = 'a1', patch: Record<string, unknown> = {}) {
  return {
    id,
    kind: 'answer',
    environment: 'ec2',
    question_count: 47,
    created_at: '2026-12-16T08:00:00Z',
    git_sha: 'fedcba9',
    llm_model: 'answer-model-x',
    strategy: 'full',
    dataset_version: 'aaaa1111bbbb2222',
    finished_at: null,
    config: {
      git_dirty: false,
      embedding_model: 'embed-model',
      reranker_model: 'rerank-model',
      defaults: { abstain_score_threshold: -7.25 },
    },
    metrics: {
      counts: { questions: 47, answerable: 39, unanswerable: 8 },
      refusals: {
        kinds: {
          answered: 35,
          correct_refusal: 7,
          wrong_refusal: 3,
          missed_refusal: 1,
          error: 1,
        },
        by_layer: {
          'correct_refusal:layer1_threshold': 4,
          'correct_refusal:layer2_marker': 3,
          'wrong_refusal:layer2_marker': 3,
        },
        stage_match: 6,
        stage_mismatch: 1,
      },
      outcomes: { error: 1, unsupported: 2, truncated: 0 },
      faithfulness: { value: 0.876, n: 33, missing: 2 },
      citation_accuracy: { value: 0.654, n: 32, missing: 3 },
      correctness: {
        levels: { correct: 21, partial: 9, incorrect: 4 },
        n: 34,
        missing: 1,
        answerable_refused: 3,
      },
      verdicts_missing: { invalid_output: 2 },
      latency: {
        embed: { p50: 11, p95: 19, n: 47 },
        end_to_end: { p50: 1234, p95: 2345, n: 36 },
        end_to_end_label: 'label from the run',
      },
      indexing: {
        docs: 6,
        pages: 58,
        chunks: 240,
        seconds: 12.5,
        docs_per_s: 0.48,
        pages_per_s: 4.64,
        chunks_per_s: 19.2,
        label: 'indexing label from the run',
      },
    },
    per_query: [],
    ...patch,
  }
}

let lists: Record<string, unknown[]>
let runs: Record<string, unknown>

beforeEach(() => {
  resetAuth(makeSession('user-1'))
  lists = { retrieval: [retrievalRun()], answer: [answerRun()] }
  runs = { r1: retrievalRun(), a1: answerRun() }
  fetchMock.mockImplementation(async (input) => {
    const url = String(input)
    const kind = new URL(url, 'http://x').searchParams.get('kind')
    if (kind) return jsonResponse(lists[kind])
    const id = url.split('/').pop()!
    return id in runs
      ? jsonResponse(runs[id])
      : jsonResponse({ detail: 'Evaluation run not found.' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

function renderPage() {
  render(
    <AuthProvider>
      <MemoryRouter initialEntries={['/evaluation']}>
        <AppRoutes />
      </MemoryRouter>
    </AuthProvider>,
  )
}

const table = (name: string) => screen.findByRole('table', { name })
const rowOf = async (tableName: string, rowName: string | RegExp) =>
  within(await table(tableName)).getByRole('row', { name: rowName })

describe('evaluation dashboard', () => {
  it('shows the empty state with the CLI command and no numbers', async () => {
    lists = { retrieval: [], answer: [] }
    renderPage()
    expect(await screen.findByText('No saved evaluation runs yet.')).toBeInTheDocument()
    expect(screen.getByText(/python -m scripts\.run_eval retrieval/)).toBeInTheDocument()
    expect(screen.getByRole('main').textContent).not.toMatch(/\d/)
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('has a nav entry', async () => {
    renderPage()
    expect(await screen.findByRole('link', { name: 'Evaluation' })).toHaveAttribute(
      'href',
      '/evaluation',
    )
  })

  it('shows each run header from the run', async () => {
    renderPage()
    await screen.findByText('Retrieval run', { selector: 'p' })
    const [retrieval, answer] = screen
      .getAllByText(/^(Retrieval|Answer) run$/, { selector: 'p' })
      .map((p) => p.parentElement!)
    expect(retrieval).toHaveTextContent('Answerable questions31')
    expect(retrieval).toHaveTextContent('Local, not official')
    expect(retrieval).toHaveTextContent('abcdef1 uncommitted changes')
    expect(retrieval).toHaveTextContent('aaaa1111bbbb')
    expect(retrieval).toHaveTextContent('embed-model · rerank-model')
    expect(retrieval).toHaveTextContent('2026-12-15 10:20 UTC')
    expect(answer).toHaveTextContent('Questions47')
    expect(answer).not.toHaveTextContent('Answerable')
    expect(answer).toHaveTextContent('EC2')
    expect(answer).not.toHaveTextContent('uncommitted')
    expect(answer).toHaveTextContent('embed-model · rerank-model · answer-model-x')
  })

  it('fills the ablation and category tables from the run, in ablation order', async () => {
    renderPage()
    const rows = within(await table('Ablations')).getAllByRole('row')
    expect(rows.map((r) => r.textContent)).toEqual([
      expect.stringContaining('Ablation'),
      'Dense310.1110.2110.3110.1210.1310.1410.161',
      '+ Dedup (defaults)310.4130.5130.6130.4230.4330.4430.463',
    ])
    expect(screen.getByText(/cannot both reach 1\.0 at every K/)).toBeInTheDocument()
    expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent(
      'tables_numbers0.322 · 0.172 · 310.471 · 0.321 · 31',
    )
  })

  it('shows refusals with their denominators and layers', async () => {
    renderPage()
    expect(await rowOf('Refusals', /^Correct refusals/)).toHaveTextContent(
      'Correct refusals7 / 8043',
    )
    expect(await rowOf('Refusals', /^Wrong refusals/)).toHaveTextContent('3 / 39003')
    expect(await rowOf('Refusals', /^Missed refusals/)).toHaveTextContent('1 / 8–––')
    expect(screen.getByText(/matched the expected stage/)).toHaveTextContent(
      'matched the expected stage: 6, mismatched: 1. Reported separately: errors 1, answers without a valid citation 2, truncated 0.',
    )
  })

  it('shows correctness out of all answerable questions, refusals included', async () => {
    renderPage()
    const rows = within(await table('Correctness'))
      .getAllByRole('row')
      .slice(1)
    expect(rows.map((r) => r.textContent)).toEqual([
      'Correct21 / 39',
      'Partial9 / 39',
      'Incorrect4 / 39',
      'Wrongly refused3 / 39',
      'Judge verdict missing1 / 39',
      'Not judged (error)1 / 39',
    ])
    expect(await rowOf('Judge scores', /^Faithfulness/)).toHaveTextContent('0.876332')
    expect(await rowOf('Judge scores', /^Citation accuracy/)).toHaveTextContent('0.654323')
    expect(screen.getByText(/Missing verdicts/)).toHaveTextContent('invalid judge output 2')
  })

  it('shows latency with the run label, and indexing throughput', async () => {
    renderPage()
    expect(await rowOf('Latency', /^Embed/)).toHaveTextContent('Embed111947')
    expect(await rowOf('Latency', /^End to end/)).toHaveTextContent(
      'End to endlabel from the run1234234536',
    )
    expect(await rowOf('Latency', /^Rerank/)).toHaveTextContent('Rerankmissingmissingmissing')
    expect(screen.getByText(/docs\/s/)).toHaveTextContent(
      '0.48 docs/s · 4.64 pages/s · 19.2 chunks/s (6 docs, 58 PDF pages, 240 chunks in 12.5 s)',
    )
    expect(screen.getByText('indexing label from the run')).toBeInTheDocument()
  })

  it('states the limits with counts from the run', async () => {
    renderPage()
    const limits = await screen.findByRole('region', { name: 'Limits' })
    expect(limits).toHaveTextContent('Only 47 questions (39 answerable), so differences')
    expect(limits).toHaveTextContent('Precision@K has a low ceiling')
    expect(limits).toHaveTextContent('same Gemini model as the answering model (answer-model-x)')
    expect(limits).toHaveTextContent('threshold -7.25')
  })

  it('warns when the two runs used different golden datasets', async () => {
    runs.a1 = answerRun('a1', { dataset_version: 'cccc3333dddd4444' })
    renderPage()
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('different golden datasets')
    expect(alert).toHaveTextContent('aaaa1111bbbb')
    expect(alert).toHaveTextContent('cccc3333dddd')
  })

  it('shows no warning when the datasets match', async () => {
    renderPage()
    await table('Correctness')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('shows missing, never 0, for missing or unexpected metrics', async () => {
    const odd = retrievalRun()
    odd.metrics = {
      dense: { overall: { ...row(0.111), mrr: 'high', recall_at_1: null }, by_category: 7 },
    } as never
    runs.r1 = odd
    runs.a1 = answerRun('a1', {
      metrics: {
        counts: { questions: 47 },
        refusals: 'broken',
        faithfulness: { value: null, n: 0, missing: 33 },
        correctness: { levels: { correct: 21 } },
        latency: 5,
        indexing: { error: 'RuntimeError' },
      },
    })
    renderPage()
    expect(await rowOf('Ablations', /^Dense/)).toHaveTextContent(
      'Dense31missing0.2110.3110.1210.1310.141missing',
    )
    expect(await rowOf('Refusals', /^Correct refusals/)).toHaveTextContent(
      'missing / missingmissingmissingmissing',
    )
    expect(await rowOf('Correctness', /^Correct/)).toHaveTextContent('Correct21 / missing')
    expect(await rowOf('Correctness', /^Not judged/)).toHaveTextContent('missing / missing')
    expect(await rowOf('Judge scores', /^Faithfulness/)).toHaveTextContent('missing033')
    expect(await rowOf('Latency', /^End to end/)).toHaveTextContent(
      'End to endmissingmissingmissingmissing',
    )
    expect(screen.getByText('Not measured: RuntimeError')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Limits' })).toHaveTextContent(
      'Only 47 questions (missing answerable)',
    )
  })

  it('survives a run with no metrics at all', async () => {
    runs.r1 = retrievalRun('r1', { metrics: {}, config: {} })
    lists.answer = []
    renderPage()
    expect(await screen.findByText('Metrics: missing')).toBeInTheDocument()
    expect(screen.getByText('Answer run: no completed answer runs.')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Limits' })).toHaveTextContent(
      'Only 31 answerable questions',
    )
  })

  it('clears a failed load when another run is picked successfully', async () => {
    lists.retrieval = [retrievalRun('r2'), retrievalRun()]
    runs.r1 = retrievalRun('r1', { question_count: 29 })
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
    fireEvent.change(screen.getByLabelText('Retrieval run'), { target: { value: 'r1' } })
    await waitFor(() =>
      expect(screen.getByText('Retrieval run', { selector: 'p' }).parentElement).toHaveTextContent(
        'Answerable questions29',
      ),
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('Evaluation run not found.')).not.toBeInTheDocument()
  })
})
