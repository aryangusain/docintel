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

const DEFAULTS = { abstain_score_threshold: -7.25, final_context_chunks: 5, use_dedup: true }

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
      defaults: DEFAULTS,
      // What run_eval saves: each ablation's full config; +dedup equals the defaults.
      ablations: { dense: { ...DEFAULTS, use_dedup: false }, '+dedup': { ...DEFAULTS } },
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
      defaults: DEFAULTS,
      judge_model: 'answer-model-x',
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
const openTab = async (name: string) => fireEvent.click(await screen.findByRole('tab', { name }))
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
    await openTab('Method and limits')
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
    // One metric at a time, n once per row: the same values the combined cells showed.
    expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent(
      'tables_numbers310.3220.471',
    )
    fireEvent.click(screen.getByRole('button', { name: 'MRR' }))
    expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent(
      'tables_numbers310.1720.321',
    )
  })

  it('shows refusals with their denominators and layers', async () => {
    renderPage()
    await openTab('Answers')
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
    await openTab('Answers')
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
    await openTab('Latency')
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
    await openTab('Method and limits')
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
    await openTab('Answers')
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
    await openTab('Answers')
    expect(await rowOf('Refusals', /^Correct refusals/)).toHaveTextContent(
      'missing / missingmissingmissingmissing',
    )
    expect(await rowOf('Correctness', /^Correct/)).toHaveTextContent('Correct21 / missing')
    expect(await rowOf('Correctness', /^Not judged/)).toHaveTextContent('missing / missing')
    expect(await rowOf('Judge scores', /^Faithfulness/)).toHaveTextContent('missing033')
    await openTab('Latency')
    expect(await rowOf('Latency', /^End to end/)).toHaveTextContent(
      'End to endmissingmissingmissingmissing',
    )
    expect(screen.getByText('Not measured: RuntimeError')).toBeInTheDocument()
    await openTab('Method and limits')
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
    await openTab('Method and limits')
    expect(screen.getByRole('region', { name: 'Limits' })).toHaveTextContent(
      'Only 31 answerable questions',
    )
  })

  it('clears a failed load when another run is picked successfully', async () => {
    lists.retrieval = [retrievalRun('r2'), retrievalRun()]
    runs.r1 = retrievalRun('r1', { question_count: 29 })
    renderPage()
    expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
    await openTab('Method and limits')
    fireEvent.change(screen.getByLabelText('Retrieval run'), { target: { value: 'r1' } })
    await waitFor(() =>
      expect(screen.getByText('Retrieval run', { selector: 'p' }).parentElement).toHaveTextContent(
        'Answerable questions29',
      ),
    )
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText('Evaluation run not found.')).not.toBeInTheDocument()
  })

  describe('headline results', () => {
    const group = (name: string) => screen.findByRole('region', { name })
    const stat = (region: HTMLElement, name: string) =>
      within(region).getByText(name, { selector: 'dt' }).parentElement!

    it('shows every headline number from the saved runs, counts as counts', async () => {
      renderPage()
      const retrieval = await group('Retrieval')
      await waitFor(() => expect(retrieval).toHaveTextContent('Recall@5'))
      // +dedup is row(0.413): recall@1 0.413, @3 0.513, @5 0.613, mrr 0.463, n 31.
      expect(
        within(retrieval)
          .getAllByRole('term')
          .map((dt) => dt.parentElement!.textContent),
      ).toEqual(['Recall@10.413', 'Recall@30.513', 'Recall@50.613', 'MRR0.463'])
      // One line for the whole box, not a note under every number.
      expect(within(retrieval).getAllByText(/Default settings/)).toHaveLength(1)
      expect(retrieval).toHaveTextContent('Default settings (+ Dedup), 31 questions')
      expect(retrieval).not.toHaveTextContent('n 31')
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('Correct answers'))
      expect(stat(answers, 'Correct answers')).toHaveTextContent('21 / 39')
      expect(stat(answers, 'Correct refusals')).toHaveTextContent('7 / 8')
      expect(stat(answers, 'Wrong refusals')).toHaveTextContent('3 / 39')
      expect(stat(answers, 'Faithfulness')).toHaveTextContent('Faithfulness0.87633 answers scored')
      expect(stat(answers, 'Citation accuracy')).toHaveTextContent(
        'Citation accuracy0.65432 answers scored',
      )
      expect(stat(answers, 'End to end, P50')).toHaveTextContent(
        'End to end, P501234 mslabel from the run',
      )
      expect(answers).toHaveTextContent('same model wrote and judged')
      expect(screen.getByRole('main').textContent).not.toMatch(/%/)
    })

    it('takes K and the default ablation from the run, never a constant', async () => {
      const defaults = { ...DEFAULTS, final_context_chunks: 3, use_dedup: false }
      runs.r1 = retrievalRun('r1', {
        config: {
          defaults,
          ablations: { dense: { ...defaults }, '+dedup': { ...defaults, use_dedup: true } },
        },
      })
      renderPage()
      const retrieval = await group('Retrieval')
      // dense is row(0.111): recall_at_3 0.211, mrr 0.161.
      await waitFor(() => expect(stat(retrieval, 'Recall@3')).toHaveTextContent('Recall@30.211'))
      expect(stat(retrieval, 'MRR')).toHaveTextContent('0.161')
      expect(retrieval).toHaveTextContent('Default settings (Dense), 31 questions')
      expect(await rowOf('Ablations', /^Dense/)).toHaveTextContent('Dense (defaults)')
      expect(await rowOf('Ablations', /^\+ Dedup/)).not.toHaveTextContent('defaults')
      expect(screen.getByRole('button', { name: 'Recall@3' })).toBeInTheDocument()
    })

    it('says missing when the run does not record its defaults', async () => {
      runs.r1 = retrievalRun('r1', { config: {} })
      renderPage()
      const retrieval = await group('Retrieval')
      await waitFor(() =>
        expect(retrieval).toHaveTextContent(
          'Default settings: missing (the run does not record them)',
        ),
      )
      for (const name of ['Recall@1', 'Recall@3', 'Recall@5', 'MRR'])
        expect(stat(retrieval, name)).toHaveTextContent(`${name}missing`)
      expect(await rowOf('Ablations', /^\+ Dedup/)).not.toHaveTextContent('defaults')
    })

    it("labels each group with its own run's environment, date and commit", async () => {
      renderPage()
      const retrieval = await group('Retrieval')
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('EC2'))
      expect(retrieval).toHaveTextContent('Local, not official')
      expect(retrieval).toHaveTextContent('2026-12-15 10:20 UTC')
      expect(retrieval).toHaveTextContent('abcdef1 uncommitted')
      expect(retrieval).not.toHaveTextContent('EC2')
      expect(answers).not.toHaveTextContent('Local')
      expect(answers).toHaveTextContent('2026-12-16 08:00 UTC')
      expect(answers).toHaveTextContent('fedcba9')
      expect(answers).not.toHaveTextContent('uncommitted')
    })

    it('says when the git state was not recorded, and nothing for a clean run', async () => {
      runs.r1 = retrievalRun('r1', { config: { ...retrievalRun().config, git_dirty: null } })
      renderPage()
      const retrieval = await group('Retrieval')
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('fedcba9'))
      expect(retrieval).toHaveTextContent('abcdef1 Git state not recorded')
      expect(retrieval).not.toHaveTextContent('uncommitted')
      expect(answers).not.toHaveTextContent('Git state') // git_dirty: false
      await openTab('Method and limits')
      const title = await screen.findByText('Retrieval run', { selector: 'p' })
      expect(title.parentElement).toHaveTextContent('abcdef1 Git state not recorded')
    })

    it('never calls an unknown environment local or EC2', async () => {
      runs.r1 = retrievalRun('r1', { environment: 'staging' })
      renderPage()
      const retrieval = await group('Retrieval')
      await waitFor(() => expect(retrieval).toHaveTextContent('Recall@5'))
      expect(retrieval).not.toHaveTextContent('Local')
      expect(retrieval).not.toHaveTextContent('EC2')
      expect(await group('Answers')).toHaveTextContent('EC2')
    })

    it('puts title and label on one unbreakable line, date and commit on the next', async () => {
      renderPage()
      for (const [name, label, date, commit] of [
        ['Retrieval', 'Local, not official', '2026-12-15 10:20 UTC', 'abcdef1'],
        ['Answers', 'EC2', '2026-12-16 08:00 UTC', 'fedcba9'],
      ]) {
        const region = await group(name)
        await waitFor(() => expect(region).toHaveTextContent(label))
        const line1 = within(region).getByRole('heading', { name }).parentElement!
        expect(line1).toHaveTextContent(`${name}${label}`)
        expect(line1).toHaveClass('whitespace-nowrap')
        const line2 = line1.nextElementSibling!
        expect(line2).toHaveTextContent(date)
        expect(line2).toHaveTextContent(commit)
        expect(line2).not.toHaveTextContent(label)
      }
    })

    it('lines up each stat on the shared grid rows, note row present even when empty', async () => {
      renderPage()
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('Correct refusals'))
      for (const dt of within(answers).getAllByRole('term')) {
        const box = dt.parentElement!
        expect(box).toHaveClass('row-span-3', 'grid-rows-subgrid')
        expect(box.children).toHaveLength(3) // label, value, note: three rows in every stat
      }
    })

    it('swaps the labels when the answer run is the local one', async () => {
      runs.r1 = retrievalRun('r1', { environment: 'ec2' })
      runs.a1 = answerRun('a1', { environment: 'local' })
      renderPage()
      const retrieval = await group('Retrieval')
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('Local, not official'))
      expect(retrieval).toHaveTextContent('EC2')
      expect(retrieval).not.toHaveTextContent('Local')
    })

    it('keeps the labels and the dataset alert visible on every tab', async () => {
      runs.a1 = answerRun('a1', { dataset_version: 'cccc3333dddd4444' })
      renderPage()
      await screen.findByRole('alert')
      for (const name of ['Retrieval', 'Answers', 'Latency', 'Method and limits']) {
        await openTab(name)
        expect(screen.getByRole('alert')).toHaveTextContent('different golden datasets')
        expect(await group('Retrieval')).toHaveTextContent('Local, not official')
        expect(await group('Answers')).toHaveTextContent('EC2')
      }
    })

    it('keeps decimals as they are: 0.990 is never 99%', async () => {
      runs.a1 = answerRun('a1', {
        metrics: { ...answerRun().metrics, faithfulness: { value: 0.99, n: 30, missing: 0 } },
      })
      renderPage()
      const answers = await group('Answers')
      await waitFor(() => expect(stat(answers, 'Faithfulness')).toHaveTextContent('0.990'))
      expect(answers).not.toHaveTextContent('99%')
    })

    it('keeps missing, not applicable and a real 0 apart', async () => {
      const metrics = { ...answerRun().metrics } as Record<string, unknown>
      metrics.faithfulness = { value: null, n: 0, missing: 0 } // nothing needed judging
      metrics.citation_accuracy = { value: 0, n: 5, missing: 0 } // a real 0
      runs.a1 = answerRun('a1', { metrics })
      renderPage()
      const answers = await group('Answers')
      await waitFor(() =>
        expect(stat(answers, 'Faithfulness')).toHaveTextContent('not applicable0 answers scored'),
      )
      expect(stat(answers, 'Citation accuracy')).toHaveTextContent('0.0005 answers scored')
      await openTab('Answers')
      expect(await rowOf('Judge scores', /^Faithfulness/)).toHaveTextContent('not applicable00')
      expect(await rowOf('Judge scores', /^Citation accuracy/)).toHaveTextContent('0.00050')
    })

    it('never shows a score for a run with no verdicts', async () => {
      const metrics = { ...answerRun().metrics } as Record<string, unknown>
      metrics.faithfulness = { value: 0.5, n: 0, missing: 33 } // inconsistent: no verdicts
      delete metrics.citation_accuracy
      runs.a1 = answerRun('a1', { metrics })
      renderPage()
      const answers = await group('Answers')
      await waitFor(() =>
        expect(stat(answers, 'Faithfulness')).toHaveTextContent('missing0 answers scored'),
      )
      expect(stat(answers, 'Citation accuracy')).toHaveTextContent('missinganswers scored: missing')
      expect(answers).not.toHaveTextContent('0.500')
    })

    // Where the judge note must appear: the Answers headline, the Answers tab and Limits.
    async function judgeTexts() {
      const answers = await group('Answers')
      await waitFor(() => expect(answers).toHaveTextContent('Correct answers'))
      const headline = answers.textContent
      await openTab('Answers')
      const tab = screen.getByRole('tabpanel').textContent
      await openTab('Method and limits')
      const limits = screen.getByRole('region', { name: 'Limits' }).textContent
      return [headline, tab, limits]
    }

    it('says the same model wrote and judged when the run records that', async () => {
      const [headline, tab, limits] = await (async () => {
        renderPage()
        return judgeTexts()
      })()
      expect(headline).toContain('The same model wrote and judged these answers')
      expect(tab).toContain('The same model wrote and judged these answers')
      expect(limits).toContain('same Gemini model as the answering model (answer-model-x)')
    })

    it('names a different judge model when the run records one', async () => {
      runs.a1 = answerRun('a1', { config: { ...answerRun().config, judge_model: 'judge-model-y' } })
      renderPage()
      const texts = await judgeTexts()
      for (const t of texts) {
        expect(t).toContain('Judged by judge-model-y; the answers were written by answer-model-x.')
        expect(t).not.toContain('same model')
      }
    })

    it('says so when the run does not record its judge model', async () => {
      const config = { ...answerRun().config } as Record<string, unknown>
      delete config.judge_model // as in runs saved before run_eval.py recorded it
      runs.a1 = answerRun('a1', { config })
      renderPage()
      const texts = await judgeTexts()
      for (const t of texts) {
        expect(t).toContain(
          'This run does not record its judge model. The evaluation script uses the answering model as its judge.',
        )
        expect(t).not.toContain('same model wrote')
      }
    })
  })

  it('explains the correct-answer count fully in the Answers tab', async () => {
    renderPage()
    await openTab('Answers')
    const rows = within(await table('Correctness'))
      .getAllByRole('row')
      .slice(1)
    // 21 + 9 + 4 + 3 + 1 + 1 = 39, the answerable total.
    const sum = rows.reduce((a, r) => a + Number(/(\d+) \//.exec(r.textContent ?? '')![1]), 0)
    expect(sum).toBe(39)
  })

  describe('states', () => {
    it('says it is loading before the run lists arrive', async () => {
      let release!: () => void
      const pending = new Promise<void>((resolve) => (release = resolve))
      const original = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (input, init) => {
        await pending
        return original(input, init)
      })
      renderPage()
      const main = await screen.findByRole('main')
      expect(await within(main).findByText('Loading…')).toHaveAttribute('role', 'status')
      expect(screen.queryByRole('tab')).not.toBeInTheDocument()
      release()
      expect(await screen.findByRole('tab', { name: 'Retrieval' })).toBeInTheDocument()
    })

    it('shows a failed request and no numbers', async () => {
      fetchMock.mockImplementation(async () => jsonResponse({ detail: 'Server error.' }, 500))
      renderPage()
      expect(await screen.findByRole('alert')).toBeInTheDocument()
      expect(screen.queryByRole('tab')).not.toBeInTheDocument()
      expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
      expect(screen.getByRole('main').textContent).not.toMatch(/\d/)
    })

    it('works with only retrieval runs saved', async () => {
      lists.answer = []
      renderPage()
      const answers = await screen.findByRole('region', { name: 'Answers' })
      expect(answers).toHaveTextContent('No answer runs saved yet.')
      expect(answers.textContent).not.toMatch(/\d/)
      expect(await table('Ablations')).toBeInTheDocument()
      expect(screen.getByRole('region', { name: 'Retrieval' })).toHaveTextContent('Recall@50.613')
      await openTab('Answers')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('No answer runs saved yet.')
      await openTab('Latency')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('No answer runs saved yet.')
    })

    it('works with only answer runs saved', async () => {
      lists.retrieval = []
      renderPage()
      const retrieval = await screen.findByRole('region', { name: 'Retrieval' })
      expect(retrieval).toHaveTextContent('No retrieval runs saved yet.')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('No retrieval runs saved yet.')
      await waitFor(() =>
        expect(screen.getByRole('region', { name: 'Answers' })).toHaveTextContent('21 / 39'),
      )
    })
  })

  describe('loading each run on its own', () => {
    // Holds back the given run ids until released; everything else answers at once.
    function hold(...ids: string[]) {
      let release!: () => void
      const pending = new Promise<void>((resolve) => (release = resolve))
      const original = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (input, init) => {
        if (ids.some((id) => String(input).endsWith(`/${id}`))) await pending
        return original(input, init)
      })
      return () => release()
    }
    const box = (name: string) => screen.findByRole('region', { name })

    it('says Not loaded for a failed run, in its box and its tab, and keeps the other run', async () => {
      delete runs.r1 // 404
      renderPage()
      expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
      expect(await box('Retrieval')).toHaveTextContent('Not loaded.')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('Not loaded.')
      expect(screen.queryByText('Loading…')).not.toBeInTheDocument()
      await waitFor(async () => expect(await box('Answers')).toHaveTextContent('21 / 39'))
      expect(await box('Answers')).not.toHaveTextContent('Not loaded.')
      await openTab('Answers')
      expect(await table('Correctness')).toBeInTheDocument()
    })

    it('never marks a run that is still loading as failed', async () => {
      delete runs.a1 // the answer run fails
      const release = hold('r1') // the retrieval run is still loading
      renderPage()
      expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
      expect(await box('Answers')).toHaveTextContent('Not loaded.')
      expect(await box('Retrieval')).toHaveTextContent('Loading…')
      expect(await box('Retrieval')).not.toHaveTextContent('Not loaded.')
      await openTab('Latency')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('Not loaded.')
      release()
      await waitFor(async () => expect(await box('Retrieval')).toHaveTextContent('0.613'))
      expect(await box('Answers')).toHaveTextContent('Not loaded.')
    })

    it('keeps the answer run loading when the retrieval run fails', async () => {
      delete runs.r1
      const release = hold('a1')
      renderPage()
      expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
      expect(await box('Retrieval')).toHaveTextContent('Not loaded.')
      expect(await box('Answers')).toHaveTextContent('Loading…')
      expect(await box('Answers')).not.toHaveTextContent('Not loaded.')
      release()
      await waitFor(async () => expect(await box('Answers')).toHaveTextContent('21 / 39'))
    })

    it('never shows the previous run under a new pick, loading or failed', async () => {
      lists.retrieval = [retrievalRun(), retrievalRun('r2')]
      renderPage()
      await waitFor(async () => expect(await box('Retrieval')).toHaveTextContent('0.613'))
      const release = hold('r2') // r2 is not in runs: it will fail once released
      fireEvent.change(screen.getByLabelText('Retrieval run'), { target: { value: 'r2' } })
      // While r2 loads: no numbers from r1 anywhere.
      expect(await box('Retrieval')).toHaveTextContent('Loading…')
      expect(await box('Retrieval')).not.toHaveTextContent('0.613')
      expect(screen.queryByRole('table', { name: 'Ablations' })).not.toBeInTheDocument()
      expect(screen.getByRole('tabpanel')).toHaveTextContent('Loading…')
      release()
      // After r2 fails: still nothing from r1.
      expect(await screen.findByRole('alert')).toHaveTextContent('Evaluation run not found.')
      expect(await box('Retrieval')).toHaveTextContent('Not loaded.')
      expect(await box('Retrieval')).not.toHaveTextContent('0.613')
      expect(screen.getByRole('tabpanel')).toHaveTextContent('Not loaded.')
      expect(screen.queryByRole('table', { name: 'Ablations' })).not.toBeInTheDocument()
      // The answer run was untouched by the retrieval pick.
      expect(await box('Answers')).toHaveTextContent('21 / 39')
    })

    it('does not reload the other run when one pick changes', async () => {
      lists.retrieval = [retrievalRun(), retrievalRun('r2')]
      runs.r2 = retrievalRun('r2')
      renderPage()
      await waitFor(async () => expect(await box('Answers')).toHaveTextContent('21 / 39'))
      const answerLoads = () =>
        fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/a1')).length
      expect(answerLoads()).toBe(1)
      fireEvent.change(screen.getByLabelText('Retrieval run'), { target: { value: 'r2' } })
      await waitFor(async () => expect(await box('Retrieval')).toHaveTextContent('0.613'))
      expect(answerLoads()).toBe(1)
    })
  })

  describe('tabs and the metric switch', () => {
    it('mounts only the active panel and moves with the arrow keys', async () => {
      renderPage()
      const first = await screen.findByRole('tab', { name: 'Retrieval' })
      expect(first).toHaveAttribute('aria-selected', 'true')
      expect(screen.getAllByRole('tabpanel')).toHaveLength(1)
      await table('Ablations')
      expect(screen.queryByRole('table', { name: 'Correctness' })).not.toBeInTheDocument()
      first.focus()
      fireEvent.keyDown(first, { key: 'ArrowRight' })
      const answers = screen.getByRole('tab', { name: 'Answers' })
      expect(answers).toHaveFocus()
      expect(answers).toHaveAttribute('aria-selected', 'true')
      expect(answers).toHaveAttribute('tabindex', '0')
      expect(first).toHaveAttribute('tabindex', '-1')
      expect(screen.queryByRole('table', { name: 'Ablations' })).not.toBeInTheDocument()
      fireEvent.keyDown(answers, { key: 'End' })
      expect(screen.getByRole('tab', { name: 'Method and limits' })).toHaveFocus()
      fireEvent.keyDown(screen.getByRole('tab', { name: 'Method and limits' }), {
        key: 'ArrowRight',
      })
      expect(first).toHaveFocus() // wraps
    })

    it('changes only the category table when the metric changes', async () => {
      renderPage()
      const ablations = await table('Ablations')
      await waitFor(() =>
        expect(screen.getByRole('region', { name: 'Answers' })).toHaveTextContent('21 / 39'),
      )
      const before = ablations.textContent
      const headline = screen.getByRole('region', { name: 'Retrieval' }).textContent
      const recall = screen.getByRole('button', { name: 'Recall@5' })
      const mrr = screen.getByRole('button', { name: 'MRR' })
      expect(recall).toHaveAttribute('aria-pressed', 'true')
      fireEvent.click(mrr)
      expect(mrr).toHaveAttribute('aria-pressed', 'true')
      expect(recall).toHaveAttribute('aria-pressed', 'false')
      expect(screen.getByRole('table', { name: 'Ablations' }).textContent).toBe(before)
      expect(screen.getByRole('region', { name: 'Retrieval' }).textContent).toBe(headline)
      expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent('0.1720.321')
    })

    it('keeps the picked runs and the metric across tab changes', async () => {
      lists.retrieval = [retrievalRun(), retrievalRun('r2')]
      runs.r2 = retrievalRun('r2', { question_count: 29, git_sha: '2222222abc' })
      renderPage()
      await table('Ablations')
      fireEvent.change(screen.getByLabelText('Retrieval run'), { target: { value: 'r2' } })
      await waitFor(() =>
        expect(screen.getByRole('region', { name: 'Retrieval' })).toHaveTextContent('2222222'),
      )
      fireEvent.click(screen.getByRole('button', { name: 'MRR' }))
      await openTab('Answers')
      await openTab('Method and limits')
      expect(screen.getByText('Retrieval run', { selector: 'p' }).parentElement).toHaveTextContent(
        'Answerable questions29',
      )
      await openTab('Retrieval')
      expect(screen.getByLabelText('Retrieval run')).toHaveValue('r2')
      expect(screen.getByRole('button', { name: 'MRR' })).toHaveAttribute('aria-pressed', 'true')
      expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent('0.1720.321')
    })

    it('shows every distinct n when ablations disagree on a category', async () => {
      const run = retrievalRun()
      ;(run.metrics.dense.by_category as Record<string, unknown>).tables_numbers = {
        ...row(0.122),
        n: 30,
      }
      runs.r1 = run
      renderPage()
      expect(await rowOf('By category', /tables_numbers/)).toHaveTextContent('tables_numbers30, 31')
    })
  })
})
