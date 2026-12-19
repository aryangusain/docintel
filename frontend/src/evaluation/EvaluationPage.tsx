import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { TriangleAlert } from 'lucide-react'
import { errorText } from '../lib/api'
import {
  at,
  count,
  fmt,
  fmtDate,
  getRun,
  keysOf,
  listRuns,
  MISSING,
  num,
  text,
  type Run,
  type RunKind,
  type RunSummary,
} from './api'
import { MetricChart } from './MetricChart'
import { PageHeader } from '../components/PageHeader'

// Names and labels only: every number on this page comes from a saved run.
const ABLATION_ORDER = ['dense', '+keyword', '+rrf', '+rerank', '+dedup']
const ABLATION_LABELS: Record<string, string> = {
  dense: 'Dense',
  '+keyword': '+ Keyword (interleave)',
  '+rrf': '+ RRF',
  '+rerank': '+ Rerank',
  '+dedup': '+ Dedup',
}
const METRICS = [
  ['recall_at_1', 'Recall@1'],
  ['recall_at_3', 'Recall@3'],
  ['recall_at_5', 'Recall@5'],
  ['precision_at_1', 'Precision@1'],
  ['precision_at_3', 'Precision@3'],
  ['precision_at_5', 'Precision@5'],
  ['mrr', 'MRR'],
] as const
const LAYERS = [
  ['layer1_no_chunks', 'Layer 1: no chunks'],
  ['layer1_threshold', 'Layer 1: below threshold'],
  ['layer2_marker', 'Layer 2: model refused'],
] as const
const LATENCY = [
  ['embed', 'Embed'],
  ['search', 'Search'],
  ['fusion', 'Fusion'],
  ['rerank', 'Rerank'],
  ['dedup', 'Dedup'],
  ['budget', 'Budget'],
  ['retrieval_total', 'Retrieval total'],
  ['first_token', 'First token'],
  ['generation_total', 'Generation total'],
  ['end_to_end', 'End to end'],
] as const
const VERDICT_REASONS: Record<string, string> = {
  unknown_source: 'judge named a source the answer did not cite',
  citation_not_judged: 'a citation was not judged',
  invalid_output: 'invalid judge output',
  rate_limited: 'rate limited',
  error: 'judge error',
}

const CLI_COMMANDS = ['retrieval', 'answer']
  .map(
    (kind) =>
      `python -m scripts.run_eval ${kind} --user-id <eval-user-id> --corpus ../eval/sample_corpus --environment local`,
  )
  .join('\n')

const NOT_APPLICABLE = 'not applicable'
const JUDGE_NOTE = 'The same model wrote and judged these answers, so it can share its blind spots.'

type CategoryMetric = 'recall' | 'mrr'
const TABS = [
  ['retrieval', 'Retrieval'],
  ['answers', 'Answers'],
  ['latency', 'Latency'],
  ['method', 'Method and limits'],
] as const
type Tab = (typeof TABS)[number][0]

const short = (v: unknown, n: number) => text(v)?.slice(0, n) ?? MISSING

/** The ablation whose saved config equals the run's saved defaults, if the run records both. */
function defaultAblation(run: Run): string | null {
  const defaults = at(run.config, 'defaults')
  const keys = keysOf(defaults)
  if (keys.length === 0) return null
  return (
    ablations(run.metrics).find((name) => {
      const config = at(run.config, 'ablations', name)
      return (
        keysOf(config).length === keys.length &&
        keys.every((k) => JSON.stringify(at(config, k)) === JSON.stringify(at(defaults, k)))
      )
    }) ?? null
  )
}

/** K of the default final context, from the run; null when the run does not record it. */
const defaultK = (run: Run) => num(at(run.config, 'defaults', 'final_context_chunks'))

function label(name: string, defaults: string | null = null) {
  const base = ABLATION_LABELS[name] ?? name
  return name === defaults ? `${base} (defaults)` : base
}

function environment(run: RunSummary): string {
  if (run.environment === 'local') return 'Local, not official'
  return run.environment === 'ec2' ? 'EC2' : MISSING
}

/** A judge mean: "not applicable" when nothing needed judging, "missing" when verdicts are. */
function judgeValue(metric: unknown): string {
  const value = num(at(metric, 'value'))
  const n = num(at(metric, 'n'))
  if (value !== null && n !== 0) return value.toFixed(3) // no verdicts: never a score
  return n === 0 && num(at(metric, 'missing')) === 0 ? NOT_APPLICABLE : MISSING
}

const withUnit = (v: string, unit: string) => (v === MISSING ? v : `${v} ${unit}`)

function scored(metric: unknown): string {
  const n = num(at(metric, 'n'))
  return n === null ? `answers scored: ${MISSING}` : `${n} ${n === 1 ? 'answer' : 'answers'} scored`
}

const JUDGE_UNRECORDED =
  'This run does not record its judge model. The evaluation script uses the answering model as its judge.'

/**
 * What the run says about its judge, never nothing. Older runs saved no judge_model (only
 * llm_model and config.gemini_model); run_eval.py judges with the same GeminiLLM that answers.
 */
function judgeNote(run: Run): string {
  const judge = text(at(run.config, 'judge_model'))
  if (judge === null) return JUDGE_UNRECORDED
  if (judge === run.llm_model) return JUDGE_NOTE
  return `Judged by ${judge}; the answers were written by ${run.llm_model ?? MISSING}.`
}

function ablations(metrics: Record<string, unknown>): string[] {
  const names = keysOf(metrics)
  return [
    ...ABLATION_ORDER.filter((n) => names.includes(n)),
    ...names.filter((n) => !ABLATION_ORDER.includes(n)).sort(),
  ]
}

function ratio(part: unknown, whole: unknown): string {
  return `${count(part)} / ${count(whole)}`
}

function Th({ children, className = '' }: { children: ReactNode; className?: string }) {
  return (
    <th scope="col" className={`px-2 py-1.5 font-normal text-muted ${className}`}>
      {children}
    </th>
  )
}

function Td({ children, data = true }: { children: ReactNode; data?: boolean }) {
  return <td className={`px-2 py-1.5 ${data ? 'data' : ''}`}>{children}</td>
}

function Table({ label: name, children }: { label: string; children: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table aria-label={name} className="w-full border-collapse text-left">
        {children}
      </table>
    </div>
  )
}

function RowHead({ children }: { children: ReactNode }) {
  return (
    <th scope="row" className="px-2 py-1.5 font-normal">
      {children}
    </th>
  )
}

const tr = 'border-b border-divider'

/** After the commit: uncommitted changes, or that nobody recorded them (no git in the image). */
function GitNote({ run, dirty }: { run: Run; dirty: string }) {
  const state = at(run.config, 'git_dirty')
  if (state === false) return null
  if (state === true) return <span className="text-danger"> {dirty}</span>
  return <span className="font-sans text-muted"> Git state not recorded</span>
}

function RunHeader({ run, title }: { run: Run; title: string }) {
  const models = [
    text(at(run.config, 'embedding_model')) ?? MISSING,
    text(at(run.config, 'reranker_model')) ?? MISSING,
    ...(run.kind === 'answer' ? [run.llm_model ?? MISSING] : []),
  ]
  const items: [string, ReactNode][] = [
    [
      // A retrieval run counts only the answerable questions (unanswerable ones are excluded).
      run.kind === 'retrieval' ? 'Answerable questions' : 'Questions',
      <span className="data">{count(run.question_count)}</span>,
    ],
    ['Environment', environment(run)],
    ['Date', <span className="data">{fmtDate(run.created_at)}</span>],
    [
      'Git',
      <>
        <span className="data">{short(run.git_sha, 7)}</span>
        <GitNote run={run} dirty="uncommitted changes" />
      </>,
    ],
    ['Golden hash', <span className="data">{short(run.dataset_version, 12)}</span>],
    ['Models', models.join(' · ')],
  ]
  return (
    <div className="border-y border-divider bg-surface px-3 py-2">
      <p className="mb-1 font-medium">{title}</p>
      <dl className="flex flex-wrap gap-x-6 gap-y-1">
        {items.map(([k, v]) => (
          <div key={k} className="min-w-0">
            <dt className="text-small text-muted">{k}</dt>
            <dd className="break-all">{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function RetrievalSection({
  run,
  metric,
  onMetric,
}: {
  run: Run
  metric: CategoryMetric
  onMetric: (m: CategoryMetric) => void
}) {
  const names = ablations(run.metrics)
  const defaults = defaultAblation(run)
  const k = defaultK(run)
  const value = (name: string, key: string, category?: string) =>
    category === undefined
      ? at(run.metrics, name, 'overall', key)
      : at(run.metrics, name, 'by_category', category, key)
  const categories = [
    ...new Set(names.flatMap((n) => keysOf(at(run.metrics, n, 'by_category')))),
  ].sort()
  const metricKey = metric === 'mrr' ? 'mrr' : k === null ? null : `recall_at_${k}`
  const recallTitle = `Recall@${k ?? MISSING}`
  // n is per category; ablations should agree, and every distinct value is shown if not.
  const nOf = (c: string) => [...new Set(names.map((n) => count(value(n, 'n', c))))].join(', ')

  return (
    <section aria-labelledby="retrieval-heading" className="space-y-4">
      <h2 id="retrieval-heading" className="text-section">
        Retrieval ablations
      </h2>
      {names.length === 0 ? (
        <p>Metrics: {MISSING}</p>
      ) : (
        <>
          <Table label="Ablations">
            <thead>
              <tr className={tr}>
                <Th>Ablation</Th>
                <Th>n</Th>
                {METRICS.map(([, title]) => (
                  <Th key={title}>{title}</Th>
                ))}
              </tr>
            </thead>
            <tbody>
              {names.map((name) => (
                <tr key={name} className={tr}>
                  <RowHead>{label(name, defaults)}</RowHead>
                  <Td>{count(value(name, 'n'))}</Td>
                  {METRICS.map(([key]) => (
                    <Td key={key}>{fmt(value(name, key))}</Td>
                  ))}
                </tr>
              ))}
            </tbody>
          </Table>
          <p className="max-w-[70ch] text-small text-muted">
            Recall@K and Precision@K cannot both reach 1.0 at every K. Questions need different
            numbers of passages: one whose evidence spans more passages than K cannot reach full
            Recall@K, and one with fewer relevant chunks than K cannot reach full Precision@K.
            Compare ablations with each other, not with 1.0.
          </p>
          <div className="grid gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-4">
            {METRICS.map(([key, title]) => (
              <MetricChart
                key={key}
                title={title}
                data={names.map((n) => ({ name: n, value: num(value(n, key)) }))}
              />
            ))}
          </div>
          <p className="text-small text-muted">Each chart repeats a column of the table above.</p>

          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-medium">By category</h3>
            <div role="group" aria-label="Category metric" className="flex gap-1">
              {(
                [
                  ['recall', recallTitle],
                  ['mrr', 'MRR'],
                ] as const
              ).map(([m, title]) => (
                <button
                  key={m}
                  type="button"
                  aria-pressed={metric === m}
                  onClick={() => onMetric(m)}
                  className={`btn px-2.5 py-1 text-small ${metric === m ? 'bg-raised text-text' : 'text-muted'}`}
                >
                  {title}
                </button>
              ))}
            </div>
          </div>
          <Table label="By category">
            <caption className="sr-only">
              {metric === 'mrr' ? 'MRR' : recallTitle} by category and ablation
            </caption>
            <thead>
              <tr className={tr}>
                <Th>Category</Th>
                <Th>n</Th>
                {names.map((n) => (
                  <Th key={n}>{label(n, defaults)}</Th>
                ))}
              </tr>
            </thead>
            <tbody>
              {categories.map((c) => (
                <tr key={c} className={tr}>
                  <RowHead>{c}</RowHead>
                  <Td>{nOf(c)}</Td>
                  {names.map((n) => (
                    <Td key={n}>{fmt(metricKey === null ? undefined : value(n, metricKey, c))}</Td>
                  ))}
                </tr>
              ))}
            </tbody>
          </Table>
        </>
      )}
    </section>
  )
}

function AnswerSection({ run }: { run: Run }) {
  const m = run.metrics
  const answerable = at(m, 'counts', 'answerable')
  const unanswerable = at(m, 'counts', 'unanswerable')
  const kind = (k: string) => at(m, 'refusals', 'kinds', k)
  const byLayer = (k: string, layer: string) => {
    const v = at(m, 'refusals', 'by_layer', `${k}:${layer}`)
    // by_layer only stores non-zero pairs; a present refusal table means zero, not missing.
    return v === undefined && at(m, 'refusals', 'by_layer') !== undefined ? 0 : v
  }
  const levels = ['correct', 'partial', 'incorrect'].map((l) => at(m, 'correctness', 'levels', l))
  const refused = at(m, 'correctness', 'answerable_refused')
  const judgeMissing = at(m, 'correctness', 'missing')
  const parts = [...levels, refused, judgeMissing].map(num)
  const total = num(answerable)
  const rest =
    total === null || parts.some((p) => p === null)
      ? null
      : total - parts.reduce<number>((a, p) => a + (p ?? 0), 0)
  const remainder = rest !== null && rest >= 0 ? rest : null // negative: inconsistent run
  const missingReasons = keysOf(at(m, 'verdicts_missing'))

  const score = (key: string, title: string) => (
    <tr key={key} className={tr}>
      <RowHead>{title}</RowHead>
      <Td>{judgeValue(at(m, key))}</Td>
      <Td>{count(at(m, key, 'n'))}</Td>
      <Td>{count(at(m, key, 'missing'))}</Td>
    </tr>
  )

  return (
    <section aria-labelledby="answer-heading" className="space-y-4">
      <h2 id="answer-heading" className="text-section">
        Answer quality
      </h2>

      <h3 className="font-medium">Refusals</h3>
      <Table label="Refusals">
        <thead>
          <tr className={tr}>
            <Th>Outcome</Th>
            <Th>Count</Th>
            {LAYERS.map(([, title]) => (
              <Th key={title}>{title}</Th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(
            [
              ['correct_refusal', 'Correct refusals', unanswerable, true],
              ['wrong_refusal', 'Wrong refusals (answerable refused)', answerable, true],
              ['missed_refusal', 'Missed refusals (unanswerable answered)', unanswerable, false],
            ] as const
          ).map(([k, title, whole, layered]) => (
            <tr key={k} className={tr}>
              <RowHead>{title}</RowHead>
              <Td>{ratio(kind(k), whole)}</Td>
              {LAYERS.map(([layer]) => (
                <Td key={layer}>{layered ? count(byLayer(k, layer)) : '–'}</Td>
              ))}
            </tr>
          ))}
        </tbody>
      </Table>
      <p className="text-small text-muted">
        Refusing layer matched the expected stage:{' '}
        <span className="data">{count(at(m, 'refusals', 'stage_match'))}</span>, mismatched:{' '}
        <span className="data">{count(at(m, 'refusals', 'stage_mismatch'))}</span>. Reported
        separately: errors <span className="data">{count(at(m, 'outcomes', 'error'))}</span>,
        answers without a valid citation{' '}
        <span className="data">{count(at(m, 'outcomes', 'unsupported'))}</span>, truncated{' '}
        <span className="data">{count(at(m, 'outcomes', 'truncated'))}</span>.
      </p>

      <h3 className="font-medium">Correctness, out of all answerable questions</h3>
      <Table label="Correctness">
        <thead>
          <tr className={tr}>
            <Th>Result</Th>
            <Th>Questions</Th>
          </tr>
        </thead>
        <tbody>
          {(
            [
              ['Correct', levels[0]],
              ['Partial', levels[1]],
              ['Incorrect', levels[2]],
              ['Wrongly refused', refused],
              ['Judge verdict missing', judgeMissing],
              ['Not judged (error)', remainder],
            ] as const
          ).map(([title, v]) => (
            <tr key={title} className={tr}>
              <RowHead>{title}</RowHead>
              <Td>{ratio(v, answerable)}</Td>
            </tr>
          ))}
        </tbody>
      </Table>

      <h3 className="font-medium">Judge scores</h3>
      <Table label="Judge scores">
        <thead>
          <tr className={tr}>
            <Th>Metric</Th>
            <Th>Mean</Th>
            <Th>n</Th>
            <Th>Missing</Th>
          </tr>
        </thead>
        <tbody>
          {score('faithfulness', 'Faithfulness (supported claims)')}
          {score('citation_accuracy', 'Citation accuracy')}
          <tr className={tr}>
            <RowHead>Correctness (judged answerable)</RowHead>
            <Td>–</Td>
            <Td>{count(at(m, 'correctness', 'n'))}</Td>
            <Td>{count(judgeMissing)}</Td>
          </tr>
        </tbody>
      </Table>
      <p className="text-small text-muted">{judgeNote(run)}</p>
      {missingReasons.length > 0 && (
        <p className="text-small text-muted">
          Missing verdicts:{' '}
          {missingReasons
            .map((r) => `${VERDICT_REASONS[r] ?? r} ${count(at(m, 'verdicts_missing', r))}`)
            .join(', ')}
          .
        </p>
      )}
    </section>
  )
}

function LatencySection({ run }: { run: Run }) {
  const lat = (k: string, f: string) => at(run.metrics, 'latency', k, f)
  const e2eLabel = text(at(run.metrics, 'latency', 'end_to_end_label')) ?? MISSING
  const indexing = at(run.metrics, 'indexing')
  const indexError = text(at(indexing, 'error'))
  const indexLabel = text(at(indexing, 'label')) ?? MISSING
  return (
    <section aria-labelledby="latency-heading" className="space-y-4">
      <h2 id="latency-heading" className="text-section">
        Latency
      </h2>
      <Table label="Latency">
        <thead>
          <tr className={tr}>
            <Th>Stage</Th>
            <Th>P50 ms</Th>
            <Th>P95 ms</Th>
            <Th>n</Th>
          </tr>
        </thead>
        <tbody>
          {LATENCY.map(([k, title]) => (
            <tr key={k} className={tr}>
              <RowHead>
                {title}
                {k === 'end_to_end' && (
                  <span className="block text-small text-muted">{e2eLabel}</span>
                )}
              </RowHead>
              <Td>{fmt(lat(k, 'p50'), 0)}</Td>
              <Td>{fmt(lat(k, 'p95'), 0)}</Td>
              <Td>{count(lat(k, 'n'))}</Td>
            </tr>
          ))}
        </tbody>
      </Table>
      <h3 className="font-medium">Indexing throughput</h3>
      {indexError ? (
        <p>Not measured: {indexError}</p>
      ) : (
        <>
          <p className="data">
            {fmt(at(indexing, 'docs_per_s'), 2)} docs/s · {fmt(at(indexing, 'pages_per_s'), 2)}{' '}
            pages/s · {fmt(at(indexing, 'chunks_per_s'), 1)} chunks/s ({count(at(indexing, 'docs'))}{' '}
            docs, {count(at(indexing, 'pages'))} PDF pages, {count(at(indexing, 'chunks'))} chunks
            in {fmt(at(indexing, 'seconds'), 1)} s)
          </p>
          <p className="text-small text-muted">{indexLabel}</p>
        </>
      )}
    </section>
  )
}

function Limits({ retrieval, answer }: { retrieval: Run | null; answer: Run | null }) {
  const threshold = fmt(at((answer ?? retrieval)?.config, 'defaults', 'abstain_score_threshold'), 2)
  return (
    <section aria-labelledby="limits-heading" className="space-y-2">
      <h2 id="limits-heading" className="text-section">
        Limits
      </h2>
      <ul className="max-w-[70ch] list-disc space-y-1 pl-5">
        <li>
          {answer ? (
            <>
              Only <span className="data">{count(at(answer.metrics, 'counts', 'questions'))}</span>{' '}
              questions (
              <span className="data">{count(at(answer.metrics, 'counts', 'answerable'))}</span>{' '}
              answerable)
            </>
          ) : (
            <>
              Only <span className="data">{count(retrieval?.question_count)}</span> answerable
              questions
            </>
          )}
          , so differences of a few points are noise.
        </li>
        <li>Precision@K has a low ceiling, because most questions have few relevant chunks.</li>
        {answer && (
          <li>
            {judgeNote(answer) === JUDGE_NOTE
              ? `The judge is the same Gemini model as the answering model (${answer.llm_model}), so it can share its blind spots.`
              : judgeNote(answer)}
          </li>
        )}
        <li>
          The abstention threshold rule (threshold <span className="data">{threshold}</span>) was
          changed after the golden scores had been seen once.
        </li>
      </ul>
    </section>
  )
}

/**
 * One headline number. Its label, value and note rows join the parent grid's rows (subgrid), so
 * labels and numbers line up across a row even when a note in it wraps.
 */
function Stat({ name, value, note }: { name: string; value: ReactNode; note?: ReactNode }) {
  return (
    <div className="row-span-3 grid min-w-0 grid-rows-subgrid gap-y-0">
      <dt className="text-small text-muted">{name}</dt>
      <dd className="data text-section">{value}</dd>
      <dd className="pb-4 text-caption text-muted">{note}</dd>
    </div>
  )
}

function Unavailable({ kind, saved, failed }: { kind: RunKind; saved: boolean; failed: boolean }) {
  const none = `No ${kind === 'retrieval' ? 'retrieval' : 'answer'} runs saved yet.`
  return <p className="text-muted">{!saved ? none : failed ? 'Not loaded.' : 'Loading…'}</p>
}

/**
 * The picked run, loaded on its own: one kind failing or loading never affects the other. State is
 * keyed by run id, so a previous run (or its error) is never shown under a new pick.
 */
function useRun(id: string | null): { run: Run | null; error: string | null } {
  const [state, setState] = useState<{ id: string; run: Run | null; error: string | null }>()
  useEffect(() => {
    if (!id) return
    const controller = new AbortController()
    getRun(id, controller.signal).then(
      (run) => setState({ id, run, error: null }),
      (err: unknown) => {
        if (!controller.signal.aborted) setState({ id, run: null, error: errorText(err) })
      },
    )
    return () => controller.abort()
  }, [id])
  return state && state.id === id ? state : { run: null, error: null }
}

/** One run's headline numbers, with the run's own environment, date and commit. */
function ResultGroup({
  title,
  kind,
  run,
  saved,
  failed,
  children,
}: {
  title: string
  kind: RunKind
  run: Run | null
  saved: boolean
  failed: boolean
  children: ReactNode
}) {
  const id = useId()
  return (
    <section
      aria-labelledby={id}
      className="min-w-0 rounded-lg border border-divider bg-surface p-4"
    >
      {/* Line 1: title and environment, never wrapping apart. Line 2: date and commit. */}
      <div className="mb-3 space-y-0.5">
        <div className="flex items-center gap-3 whitespace-nowrap">
          <h2 id={id} className="text-section">
            {title}
          </h2>
          {run && (
            <span
              className={`rounded-sm border px-1.5 text-small ${run.environment === 'local' ? 'border-control text-text' : 'border-divider text-muted'}`}
            >
              {environment(run)}
            </span>
          )}
        </div>
        {run && (
          <p className="flex flex-wrap gap-x-2 text-small text-muted">
            <span className="data">{fmtDate(run.created_at)}</span>
            <span className="data">
              {short(run.git_sha, 7)}
              <GitNote run={run} dirty="uncommitted" />
            </span>
          </p>
        )}
      </div>
      {run ? children : <Unavailable kind={kind} saved={saved} failed={failed} />}
    </section>
  )
}

const HEADLINE_RETRIEVAL = METRICS.filter(([key]) => key.startsWith('recall_') || key === 'mrr')

function RetrievalHeadline({ run }: { run: Run }) {
  const name = defaultAblation(run)
  const overall = (key: string) =>
    name === null ? undefined : at(run.metrics, name, 'overall', key)
  return (
    <>
      <dl className="grid grid-cols-2 gap-x-4">
        {HEADLINE_RETRIEVAL.map(([key, title]) => (
          <Stat key={key} name={title} value={fmt(overall(key))} />
        ))}
      </dl>
      <p className="text-small text-muted">
        {name === null
          ? `Default settings: ${MISSING} (the run does not record them)`
          : `Default settings (${label(name)}), ${count(overall('n'))} questions`}
      </p>
    </>
  )
}

function AnswerHeadline({ run }: { run: Run }) {
  const m = run.metrics
  const answerable = at(m, 'counts', 'answerable')
  const unanswerable = at(m, 'counts', 'unanswerable')
  return (
    <>
      <dl className="grid grid-cols-2 gap-x-4 sm:grid-cols-3">
        <Stat
          name="Correct answers"
          value={ratio(at(m, 'correctness', 'levels', 'correct'), answerable)}
          note="the rest: see Answers"
        />
        <Stat
          name="Correct refusals"
          value={ratio(at(m, 'refusals', 'kinds', 'correct_refusal'), unanswerable)}
        />
        <Stat
          name="Wrong refusals"
          value={ratio(at(m, 'refusals', 'kinds', 'wrong_refusal'), answerable)}
        />
        <Stat
          name="Faithfulness"
          value={judgeValue(at(m, 'faithfulness'))}
          note={scored(at(m, 'faithfulness'))}
        />
        <Stat
          name="Citation accuracy"
          value={judgeValue(at(m, 'citation_accuracy'))}
          note={scored(at(m, 'citation_accuracy'))}
        />
        <Stat
          name="End to end, P50"
          value={withUnit(fmt(at(m, 'latency', 'end_to_end', 'p50'), 0), 'ms')}
          note={text(at(m, 'latency', 'end_to_end_label')) ?? MISSING}
        />
      </dl>
      <p className="mt-3 text-caption text-muted">{judgeNote(run)}</p>
    </>
  )
}

function Picker({
  kind,
  runs,
  value,
  onChange,
}: {
  kind: RunKind
  runs: RunSummary[]
  value: string | null
  onChange: (id: string) => void
}) {
  const id = useId()
  const title = kind === 'retrieval' ? 'Retrieval run' : 'Answer run'
  if (runs.length === 0)
    return (
      <p className="text-muted">
        {title}: no completed {kind} runs.
      </p>
    )
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-small text-muted">
        {title}
      </label>
      <select
        id={id}
        className="field data w-auto"
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value)}
      >
        {runs.map((r) => (
          <option key={r.id} value={r.id}>
            {fmtDate(r.created_at)} · {r.environment} · {short(r.git_sha, 7)}
          </option>
        ))}
      </select>
    </div>
  )
}

type Lists = { retrieval: RunSummary[]; answer: RunSummary[] }

export function EvaluationPage() {
  const [lists, setLists] = useState<Lists | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [picked, setPicked] = useState<Record<RunKind, string | null>>({
    retrieval: null,
    answer: null,
  })
  const [tab, setTab] = useState<Tab>('retrieval')
  const [metric, setMetric] = useState<CategoryMetric>('recall')
  const tabRefs = useRef<(HTMLButtonElement | null)[]>([])
  const baseId = useId()

  function onTabKey(event: KeyboardEvent<HTMLButtonElement>) {
    const i = TABS.findIndex(([t]) => t === tab)
    const next =
      event.key === 'ArrowRight'
        ? (i + 1) % TABS.length
        : event.key === 'ArrowLeft'
          ? (i - 1 + TABS.length) % TABS.length
          : event.key === 'Home'
            ? 0
            : event.key === 'End'
              ? TABS.length - 1
              : null
    if (next === null) return
    event.preventDefault()
    setTab(TABS[next][0])
    tabRefs.current[next]?.focus()
  }

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      listRuns('retrieval', controller.signal),
      listRuns('answer', controller.signal),
    ]).then(
      ([retrieval, answer]) => {
        setLists({ retrieval, answer })
        // The API lists newest first: default to the latest of each kind.
        setPicked({ retrieval: retrieval[0]?.id ?? null, answer: answer[0]?.id ?? null })
      },
      (err: unknown) => {
        if (!controller.signal.aborted) setError(errorText(err))
      },
    )
    return () => controller.abort()
  }, [])

  const { run: retrieval, error: retrievalError } = useRun(picked.retrieval)
  const { run: answer, error: answerError } = useRun(picked.answer)
  const runErrors = [...new Set([retrievalError, answerError].filter((e) => e !== null))]

  function pick(kind: RunKind, id: string) {
    setPicked((p) => ({ ...p, [kind]: id }))
  }

  const empty = lists && lists.retrieval.length === 0 && lists.answer.length === 0
  const mismatch = retrieval && answer && retrieval.dataset_version !== answer.dataset_version

  return (
    <div className="space-y-6">
      <PageHeader title="Evaluation" />
      {[...(error ? [error] : []), ...runErrors].map((message) => (
        <p key={message} role="alert" className="text-danger">
          {message}
        </p>
      ))}
      {!lists && !error && (
        <p role="status" className="text-muted">
          Loading…
        </p>
      )}
      {empty && (
        <div className="space-y-2">
          <p>No saved evaluation runs yet.</p>
          <p className="text-muted">Runs are created from the backend folder with the eval CLI:</p>
          <pre className="data overflow-x-auto rounded-md bg-surface p-3">{CLI_COMMANDS}</pre>
        </div>
      )}
      {lists && !empty && (
        <>
          <div className="flex flex-wrap gap-x-6 gap-y-3">
            <Picker
              kind="retrieval"
              runs={lists.retrieval}
              value={picked.retrieval}
              onChange={(id) => pick('retrieval', id)}
            />
            <Picker
              kind="answer"
              runs={lists.answer}
              value={picked.answer}
              onChange={(id) => pick('answer', id)}
            />
          </div>
          {mismatch && (
            <p role="alert" className="flex items-start gap-2 text-danger">
              <TriangleAlert aria-hidden="true" className="mt-0.5 size-4 shrink-0" />
              <span>
                These runs used different golden datasets (retrieval{' '}
                <span className="data">{short(retrieval.dataset_version, 12)}</span>, answers{' '}
                <span className="data">{short(answer.dataset_version, 12)}</span>). Their numbers
                are not comparable.
              </span>
            </p>
          )}
          <div className="grid gap-4 lg:grid-cols-2">
            <ResultGroup
              title="Retrieval"
              kind="retrieval"
              run={retrieval}
              saved={lists.retrieval.length > 0}
              failed={retrievalError !== null}
            >
              {retrieval && <RetrievalHeadline run={retrieval} />}
            </ResultGroup>
            <ResultGroup
              title="Answers"
              kind="answer"
              run={answer}
              saved={lists.answer.length > 0}
              failed={answerError !== null}
            >
              {answer && <AnswerHeadline run={answer} />}
            </ResultGroup>
          </div>

          <div>
            <div
              role="tablist"
              aria-label="Evaluation details"
              // Wraps instead of scrolling: no scroll box to clip focus rings or overflow by the
              // underline. The divider is an inset shadow, so the underline needs no negative margin.
              className="flex flex-wrap gap-x-1 shadow-[inset_0_-1px_0_var(--color-divider)]"
            >
              {TABS.map(([t, title], i) => (
                <button
                  key={t}
                  ref={(el) => {
                    tabRefs.current[i] = el
                  }}
                  id={`${baseId}-tab-${t}`}
                  type="button"
                  role="tab"
                  aria-selected={tab === t}
                  aria-controls={`${baseId}-panel-${t}`}
                  tabIndex={tab === t ? 0 : -1}
                  onClick={() => setTab(t)}
                  onKeyDown={onTabKey}
                  className={`shrink-0 rounded-t-md border-b-2 px-3 py-2 whitespace-nowrap ${
                    tab === t
                      ? 'border-accent font-medium text-text'
                      : 'border-transparent text-muted hover:text-text'
                  }`}
                >
                  {title}
                </button>
              ))}
            </div>
            {/* Only the active panel is mounted; the picked runs and the metric live above it. */}
            <div
              role="tabpanel"
              id={`${baseId}-panel-${tab}`}
              aria-labelledby={`${baseId}-tab-${tab}`}
              tabIndex={0}
              className="space-y-8 pt-6"
            >
              {tab === 'retrieval' &&
                (retrieval ? (
                  <RetrievalSection run={retrieval} metric={metric} onMetric={setMetric} />
                ) : (
                  <Unavailable
                    kind="retrieval"
                    saved={lists.retrieval.length > 0}
                    failed={retrievalError !== null}
                  />
                ))}
              {tab === 'answers' &&
                (answer ? (
                  <AnswerSection run={answer} />
                ) : (
                  <Unavailable
                    kind="answer"
                    saved={lists.answer.length > 0}
                    failed={answerError !== null}
                  />
                ))}
              {tab === 'latency' &&
                (answer ? (
                  <LatencySection run={answer} />
                ) : (
                  <Unavailable
                    kind="answer"
                    saved={lists.answer.length > 0}
                    failed={answerError !== null}
                  />
                ))}
              {tab === 'method' && (
                <>
                  {retrieval && <RunHeader run={retrieval} title="Retrieval run" />}
                  {answer && <RunHeader run={answer} title="Answer run" />}
                  {(retrieval || answer) && <Limits retrieval={retrieval} answer={answer} />}
                  <section aria-labelledby="cli-heading" className="space-y-2">
                    <h2 id="cli-heading" className="text-section">
                      Creating runs
                    </h2>
                    <p className="text-muted">From the backend folder, with the eval CLI:</p>
                    <pre className="data overflow-x-auto rounded-md bg-surface p-3">
                      {CLI_COMMANDS}
                    </pre>
                  </section>
                </>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
