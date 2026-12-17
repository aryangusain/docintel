import { useEffect, useId, useState, type ReactNode } from 'react'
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
  '+dedup': '+ Dedup (defaults)',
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

const short = (v: unknown, n: number) => text(v)?.slice(0, n) ?? MISSING
const label = (name: string) => ABLATION_LABELS[name] ?? name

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

function RunHeader({ run, title }: { run: Run; title: string }) {
  const local = run.environment === 'local'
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
    ['Environment', local ? 'Local, not official' : run.environment === 'ec2' ? 'EC2' : MISSING],
    ['Date', <span className="data">{fmtDate(run.created_at)}</span>],
    [
      'Git',
      <>
        <span className="data">{short(run.git_sha, 7)}</span>
        {at(run.config, 'git_dirty') === true && (
          <span className="text-danger"> uncommitted changes</span>
        )}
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

function RetrievalSection({ run }: { run: Run }) {
  const names = ablations(run.metrics)
  const metric = (name: string, key: string, category?: string) =>
    category === undefined
      ? at(run.metrics, name, 'overall', key)
      : at(run.metrics, name, 'by_category', category, key)
  const categories = [
    ...new Set(names.flatMap((n) => keysOf(at(run.metrics, n, 'by_category')))),
  ].sort()

  return (
    <section aria-labelledby="retrieval-heading" className="space-y-4">
      <h2 id="retrieval-heading" className="text-title font-semibold">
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
                  <RowHead>{label(name)}</RowHead>
                  <Td>{count(metric(name, 'n'))}</Td>
                  {METRICS.map(([key]) => (
                    <Td key={key}>{fmt(metric(name, key))}</Td>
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
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {METRICS.map(([key, title]) => (
              <MetricChart
                key={key}
                title={title}
                data={names.map((n) => ({ name: n, value: num(metric(n, key)) }))}
              />
            ))}
          </div>
          <h3 className="font-medium">By category: Recall@5 and MRR</h3>
          <Table label="By category">
            <thead>
              <tr className={tr}>
                <Th>Category</Th>
                {names.map((n) => (
                  <Th key={n}>
                    {label(n)}
                    <span className="block text-small">R@5 · MRR · n</span>
                  </Th>
                ))}
              </tr>
            </thead>
            <tbody>
              {categories.map((c) => (
                <tr key={c} className={tr}>
                  <RowHead>{c}</RowHead>
                  {names.map((n) => (
                    <Td key={n}>
                      {fmt(metric(n, 'recall_at_5', c))} · {fmt(metric(n, 'mrr', c))} ·{' '}
                      {count(metric(n, 'n', c))}
                    </Td>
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
      <Td>{fmt(at(m, key, 'value'))}</Td>
      <Td>{count(at(m, key, 'n'))}</Td>
      <Td>{count(at(m, key, 'missing'))}</Td>
    </tr>
  )

  return (
    <section aria-labelledby="answer-heading" className="space-y-4">
      <h2 id="answer-heading" className="text-title font-semibold">
        Answers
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
      <h2 id="latency-heading" className="text-title font-semibold">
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
      <h2 id="limits-heading" className="text-title font-semibold">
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
        <li>
          The judge is the same Gemini model as the answering model
          {answer?.llm_model ? ` (${answer.llm_model})` : ''}, so it can share its blind spots.
        </li>
        <li>
          The abstention threshold rule (threshold <span className="data">{threshold}</span>) was
          changed after the golden scores had been seen once.
        </li>
      </ul>
    </section>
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
  const [runs, setRuns] = useState<Record<RunKind, Run | null>>({ retrieval: null, answer: null })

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

  useEffect(() => {
    const controller = new AbortController()
    for (const kind of ['retrieval', 'answer'] as const) {
      const id = picked[kind]
      if (!id) continue
      getRun(id, controller.signal).then(
        (run) => setRuns((prev) => ({ ...prev, [kind]: run })),
        (err: unknown) => {
          if (!controller.signal.aborted) setError(errorText(err))
        },
      )
    }
    return () => controller.abort()
  }, [picked])

  function pick(kind: RunKind, id: string) {
    setError(null) // an earlier failed load must not stay on screen next to the new run
    setPicked((p) => ({ ...p, [kind]: id }))
  }

  const retrieval = runs.retrieval?.id === picked.retrieval ? runs.retrieval : null
  const answer = runs.answer?.id === picked.answer ? runs.answer : null
  const empty = lists && lists.retrieval.length === 0 && lists.answer.length === 0
  const mismatch = retrieval && answer && retrieval.dataset_version !== answer.dataset_version

  return (
    <div className="space-y-8">
      <PageHeader title="Evaluation" />
      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}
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
          <div className="flex flex-wrap gap-6">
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
          {retrieval && <RunHeader run={retrieval} title="Retrieval run" />}
          {answer && <RunHeader run={answer} title="Answer run" />}
          {retrieval && <RetrievalSection run={retrieval} />}
          {answer && <AnswerSection run={answer} />}
          {answer && <LatencySection run={answer} />}
          {(retrieval || answer) && <Limits retrieval={retrieval} answer={answer} />}
        </>
      )}
    </div>
  )
}
