import { useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react'
import { flushSync } from 'react-dom'
import { ChevronRight, CircleCheck, CircleMinus } from 'lucide-react'
import { DocumentFilter } from '../chat/DocumentFilter'
import { PageHeader } from '../components/PageHeader'
import { listDocuments, type DocumentItem } from '../documents/api'
import { errorText } from '../lib/api'
import {
  formatScore,
  location,
  NUMBER_FIELDS,
  retrieve,
  TOGGLES,
  type NumberField,
  type Overrides,
  type PlaygroundResult,
  type StageName,
  type Toggle,
} from './api'
import { ComparisonTable } from './ComparisonTable'
import { compareRows } from './compare'

const MAX_QUESTION_CHARS = 1000

const NUMBER_LABELS: Record<NumberField, string> = {
  dense_candidates: 'Dense candidates',
  keyword_candidates: 'Keyword candidates',
  rerank_candidates: 'Rerank candidates',
  final_context_chunks: 'Final chunks',
  rrf_k: 'RRF k',
  context_token_budget: 'Token budget',
}
// Upper bounds mirror the backend's RetrievalConfig; the server stays authoritative and also
// checks the rules between fields (for example final chunks <= rerank candidates).
const NUMBER_MAX: Record<NumberField, number> = {
  dense_candidates: 100,
  keyword_candidates: 100,
  rerank_candidates: 30,
  final_context_chunks: 20,
  rrf_k: 1000,
  context_token_budget: 8000,
}
const TOGGLE_LABELS: Record<Toggle, string> = {
  use_keyword: 'Keyword search',
  use_rrf: 'RRF fusion',
  use_rerank: 'Reranking',
  use_dedup: 'Dedup',
}

const FAILURE: Record<string, string> = {
  busy: 'Reranker busy: fused order kept.',
  load_failed: 'Reranker failed to load: fused order kept.',
  error: 'Reranker error: fused order kept.',
}

const EMPTY_NUMBERS = Object.fromEntries(NUMBER_FIELDS.map((f) => [f, ''])) as Record<
  NumberField,
  string
>
const ALL_ON = Object.fromEntries(TOGGLES.map((t) => [t, true])) as Record<Toggle, boolean>

function overridesFrom(numbers: Record<NumberField, string>, toggles: Record<Toggle, boolean>) {
  const out: Overrides = {
    ...toggles,
    use_rrf: toggles.use_keyword && toggles.use_rrf, // RRF needs keyword search
  }
  // An empty field keeps the server default; anything else was checked before sending.
  for (const f of NUMBER_FIELDS) if (numbers[f].trim() !== '') out[f] = Number(numbers[f])
  return out
}

/** Empty (server default) or a whole number within the backend's bounds. */
function validNumber(value: string, field: NumberField, input: HTMLInputElement | null): boolean {
  if (input?.validity.badInput) return false // the browser could not parse what was typed
  const v = value.trim()
  if (v === '') return true
  return /^\d+$/.test(v) && Number(v) >= 1 && Number(v) <= NUMBER_MAX[field]
}

const ms = (value: number | null | undefined) => (value == null ? '–' : `${value.toFixed(0)} ms`)

export function PlaygroundPage() {
  const [question, setQuestion] = useState('')
  const [ready, setReady] = useState<DocumentItem[] | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [numbers, setNumbers] = useState(EMPTY_NUMBERS)
  const [toggles, setToggles] = useState(ALL_ON)
  const [advancedOpen, setAdvancedOpen] = useState(false)
  const [fieldError, setFieldError] = useState<NumberField | null>(null)
  const [result, setResult] = useState<PlaygroundResult | null>(null)
  const [runId, setRunId] = useState(0) // a new table (collapsed, top rows) for every run
  const [asked, setAsked] = useState('') // the question the shown result belongs to
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const controllerRef = useRef<AbortController | null>(null)
  const fieldRefs = useRef(new Map<NumberField, HTMLInputElement>())
  const id = useId()

  const applyDocuments = useCallback((all: DocumentItem[]) => {
    const list = all.filter((d) => d.status === 'ready')
    setReady(list)
    setSelected((prev) => prev.filter((s) => list.some((d) => d.id === s)))
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    listDocuments(controller.signal).then(applyDocuments, () => {})
    return () => {
      controller.abort()
      controllerRef.current?.abort()
    }
  }, [applyDocuments])

  async function run(event: FormEvent) {
    event.preventDefault()
    const q = question.trim()
    if (!q || busy) return
    const invalid = NUMBER_FIELDS.find(
      (f) => !validNumber(numbers[f], f, fieldRefs.current.get(f) ?? null),
    )
    if (invalid) {
      // The field may sit in the closed section: open it first, then focus the field.
      flushSync(() => {
        setAdvancedOpen(true)
        setFieldError(invalid)
      })
      fieldRefs.current.get(invalid)?.focus()
      return
    }
    setFieldError(null)
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setBusy(true)
    setError(null)
    setResult(null) // a failed run must never leave the previous result on screen
    try {
      const out = await retrieve(
        q,
        selected.length > 0 ? selected : null,
        overridesFrom(numbers, toggles),
        controller.signal,
      )
      setResult(out)
      setRunId((n) => n + 1)
      setAsked(q)
    } catch (err) {
      if (!controller.signal.aborted) setError(errorText(err))
    } finally {
      if (!controller.signal.aborted) setBusy(false)
    }
  }

  const view = useMemo(() => {
    if (!result) return null
    const stage = (name: StageName) => result.stages.find((s) => s.stage === name)
    const rows = compareRows(result)
    return { stage, rows, keys: new Map(rows.map((r) => [r.chunkId, r.key])) }
  }, [result])

  const modified =
    NUMBER_FIELDS.some((f) => numbers[f].trim() !== '') || TOGGLES.some((t) => !toggles[t])

  const notes: { text: string; failed?: boolean }[] = []
  let order = ''
  let cutoff = ''
  if (result && view) {
    const status = (name: StageName) => view.stage(name)?.status ?? 'skipped'
    const ran = (name: StageName) => status(name) === 'ok'
    // Only stages that ran give an order: a failed or skipped rerank never orders the rows.
    order = `Ordered by ${[
      ran('rerank') && 'reranked',
      ran('fusion') && 'hybrid',
      ran('dense') && 'semantic',
      ran('keyword') && 'keyword',
    ]
      .filter(Boolean)
      .join(', then ')} rank.`
    const n = result.config.rerank_candidates // the backend cuts the fused list to this length
    if (ran('fusion') && ran('rerank'))
      cutoff = `Only the top ${n} hybrid candidates are kept and reranked, so “–” under Hybrid or Reranked does not always mean a poor match.`
    else if (ran('fusion'))
      cutoff = `The hybrid list keeps only the top ${n} candidates, so “–” under Hybrid does not always mean a poor match.`
    else if (ran('rerank'))
      cutoff = `Only the top ${n} semantic candidates are reranked, so “–” under Reranked does not always mean a poor match.`
    if (status('keyword') === 'skipped')
      notes.push({ text: 'Keyword search was off for this run, so there is no hybrid list.' })
    else if (status('fusion') === 'ok' && !result.config.use_rrf)
      notes.push({ text: 'RRF was off: the hybrid list interleaves semantic and keyword ranks.' })
    const rerank = view.stage('rerank')
    if (rerank?.status === 'failed')
      notes.push({
        text: `${FAILURE[rerank.reason ?? 'error'] ?? FAILURE.error} Nothing was reranked.`,
        failed: true,
      })
    else if (status('rerank') === 'skipped')
      notes.push({ text: 'Reranking was off for this run: nothing was reranked.' })
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Retrieval playground" />

      <form onSubmit={(e) => void run(e)} noValidate className="space-y-4">
        <div>
          <label htmlFor={`${id}-q`} className="mb-1.5 block font-medium">
            Question
          </label>
          <textarea
            id={`${id}-q`}
            rows={2}
            maxLength={MAX_QUESTION_CHARS}
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            className="field resize-y"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          {ready && ready.length > 0 && (
            <DocumentFilter
              ready={ready}
              selected={selected}
              onChange={setSelected}
              onOpen={() => void listDocuments().then(applyDocuments, () => {})}
              placement="below"
            />
          )}
          <button
            type="submit"
            className="btn btn-primary ml-auto"
            disabled={busy || !question.trim()}
          >
            {busy ? 'Running…' : 'Run retrieval'}
          </button>
        </div>

        <details
          open={advancedOpen}
          onToggle={(e) => setAdvancedOpen(e.currentTarget.open)}
          className="group rounded-md border border-divider"
        >
          <summary className="flex cursor-pointer list-none items-center gap-2 px-3 py-2 font-medium [&::-webkit-details-marker]:hidden">
            <ChevronRight
              aria-hidden="true"
              className="size-4 text-muted transition-transform group-open:rotate-90 motion-reduce:transition-none"
            />
            Advanced settings
            {modified && (
              <span className="rounded-sm border border-control px-1.5 text-caption font-normal text-muted">
                Modified
              </span>
            )}
          </summary>
          <div className="space-y-4 border-t border-divider px-3 py-3">
            <fieldset className="grid grid-cols-2 gap-x-4 gap-y-3 sm:grid-cols-3 lg:grid-cols-6">
              <legend className="sr-only">Candidate counts</legend>
              {NUMBER_FIELDS.map((f) => {
                const invalid = fieldError === f
                return (
                  <div key={f}>
                    <label htmlFor={`${id}-${f}`} className="block text-small text-muted">
                      {NUMBER_LABELS[f]}
                    </label>
                    <input
                      id={`${id}-${f}`}
                      ref={(el) => {
                        if (el) fieldRefs.current.set(f, el)
                        else fieldRefs.current.delete(f)
                      }}
                      type="number"
                      inputMode="numeric"
                      min={1}
                      max={NUMBER_MAX[f]}
                      step={1}
                      value={numbers[f]}
                      placeholder={result ? String(result.config[f]) : 'default'}
                      aria-invalid={invalid || undefined}
                      aria-describedby={invalid ? `${id}-${f}-error` : undefined}
                      onChange={(e) => {
                        setNumbers((prev) => ({ ...prev, [f]: e.target.value }))
                        if (invalid) setFieldError(null)
                      }}
                      className={`field data mt-1 ${invalid ? 'border-danger' : ''}`}
                    />
                    {invalid && (
                      <p id={`${id}-${f}-error`} className="mt-1 text-small text-danger">
                        Enter a whole number from 1 to {NUMBER_MAX[f]}, or leave it empty for the
                        default.
                      </p>
                    )}
                  </div>
                )
              })}
            </fieldset>
            <fieldset className="flex flex-wrap gap-x-6 gap-y-2">
              <legend className="sr-only">Stages</legend>
              {TOGGLES.map((t) => {
                const disabled = t === 'use_rrf' && !toggles.use_keyword
                return (
                  <label key={t} className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      className="accent-accent"
                      checked={toggles[t] && !disabled}
                      disabled={disabled}
                      onChange={(e) => setToggles((prev) => ({ ...prev, [t]: e.target.checked }))}
                    />
                    {TOGGLE_LABELS[t]}
                  </label>
                )
              })}
            </fieldset>
          </div>
        </details>

        <p className="text-small text-muted">
          Each run uses one question from your daily limit. No answer is generated.
        </p>
      </form>

      {error && (
        <p role="alert" className="text-danger">
          {error}
        </p>
      )}

      <p role="status" className="sr-only">
        {busy ? 'Running retrieval…' : result ? 'Retrieval results ready.' : ''}
      </p>

      {result && view && (
        // Announced as one line above: a live region around the table would read it all out.
        <div className="space-y-8">
          <section aria-label="Comparison" className="space-y-3">
            <p>
              <span className="text-muted">Results for: </span>
              {asked}
            </p>
            {notes.map((n) => (
              <p key={n.text} role="note" className={n.failed ? 'text-danger' : 'text-muted'}>
                {n.text}
              </p>
            ))}
            <p className="text-small text-muted">{order}</p>
            {view.rows.length === 0 ? (
              <p className="text-muted">No matches.</p>
            ) : (
              <ComparisonTable key={runId} rows={view.rows} chunks={result.chunks} />
            )}
            <div className="space-y-1 text-small text-muted">
              {cutoff && <p>{cutoff}</p>}
              <p>
                “–”: the stage ran but this chunk is not in its list. Off: the stage did not run.
                Failed: it did not finish.
              </p>
            </div>
          </section>

          <section aria-label="Final context">
            <h2 className="mb-2 text-section">Final context</h2>
            {(view.stage('final')?.items.length ?? 0) === 0 ? (
              <p className="text-muted">No chunks reach the context.</p>
            ) : (
              <ol className="divide-y divide-divider border-y border-divider">
                {view.stage('final')!.items.map((item) => {
                  const chunk = result.chunks[item.chunk_id]
                  const inContext =
                    view.stage('budget')?.items.some((b) => b.chunk_id === item.chunk_id) ?? false
                  const Icon = inContext ? CircleCheck : CircleMinus
                  return (
                    <li
                      key={item.chunk_id}
                      className="flex flex-wrap items-center gap-x-3 gap-y-1 py-1.5"
                    >
                      <span className="data w-6 text-muted">{item.rank}</span>
                      <span className="data w-8">{view.keys.get(item.chunk_id)}</span>
                      <span className="min-w-0 flex-1 break-words">
                        {chunk.filename} <span className="data text-muted">{location(chunk)}</span>
                      </span>
                      <span className="data text-muted">{chunk.token_count} tokens</span>
                      <span
                        className={`flex w-40 items-center gap-1 ${inContext ? 'text-success' : 'text-muted'}`}
                      >
                        <Icon aria-hidden="true" className="size-4" />
                        {inContext ? 'In context' : 'Dropped by budget'}
                      </span>
                    </li>
                  )
                })}
              </ol>
            )}
          </section>

          <section aria-label="Timing and abstention">
            <h2 className="mb-2 text-section">Timing</h2>
            <dl className="flex flex-wrap gap-x-6 gap-y-2">
              {(
                [
                  ['Embed', result.embed_ms],
                  ['Search', result.search_ms],
                  ['Fusion', view.stage('fusion')?.ms],
                  ['Rerank', view.stage('rerank')?.ms],
                  ['Dedup', view.stage('dedup')?.ms],
                  ['Budget', view.stage('budget')?.ms],
                  ['Total', result.total_ms],
                ] as const
              ).map(([label, value]) => (
                <div key={label}>
                  <dt className="text-small text-muted">{label}</dt>
                  <dd className="data">{ms(value)}</dd>
                </div>
              ))}
              <div>
                <dt className="text-small text-muted">Top rerank score</dt>
                <dd className="data">
                  {formatScore(result.top_score, 2)} (threshold {result.threshold.toFixed(2)})
                </dd>
              </div>
              <div>
                <dt className="text-small text-muted">Layer 1 abstention</dt>
                <dd className={result.would_abstain ? 'text-danger' : ''}>
                  {result.would_abstain
                    ? 'Would refuse without calling the LLM'
                    : 'Passes: the LLM would be called'}
                </dd>
              </div>
            </dl>
          </section>
        </div>
      )}
    </div>
  )
}
