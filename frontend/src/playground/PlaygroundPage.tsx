import { useCallback, useEffect, useId, useMemo, useRef, useState, type FormEvent } from 'react'
import { CircleCheck, CircleMinus } from 'lucide-react'
import { DocumentFilter } from '../chat/DocumentFilter'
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
  type TraceItem,
} from './api'
import { StageTable } from './StageTable'
import { PageHeader } from '../components/PageHeader'

const MAX_QUESTION_CHARS = 1000
const STAGE_ORDER: StageName[] = [
  'dense',
  'keyword',
  'fusion',
  'rerank',
  'dedup',
  'final',
  'budget',
]

const NUMBER_LABELS: Record<NumberField, string> = {
  dense_candidates: 'Dense candidates',
  keyword_candidates: 'Keyword candidates',
  rerank_candidates: 'Rerank candidates',
  final_context_chunks: 'Final chunks',
  rrf_k: 'RRF k',
  context_token_budget: 'Token budget',
}
const TOGGLE_LABELS: Record<Toggle, string> = {
  use_keyword: 'Keyword search',
  use_rrf: 'RRF fusion',
  use_rerank: 'Reranking',
  use_dedup: 'Dedup',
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
  // An empty field keeps the server default; anything else goes as typed (the server checks it).
  for (const f of NUMBER_FIELDS) if (numbers[f].trim() !== '') out[f] = Number(numbers[f])
  return out
}

function ranks(items: TraceItem[] | undefined): Map<string, number> {
  return new Map((items ?? []).map((i) => [i.chunk_id, i.rank]))
}

const ms = (value: number | null | undefined) => (value == null ? '–' : `${value.toFixed(0)} ms`)

export function PlaygroundPage() {
  const [question, setQuestion] = useState('')
  const [ready, setReady] = useState<DocumentItem[] | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [numbers, setNumbers] = useState(EMPTY_NUMBERS)
  const [toggles, setToggles] = useState(ALL_ON)
  const [result, setResult] = useState<PlaygroundResult | null>(null)
  const [asked, setAsked] = useState('') // the question the shown result belongs to
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const controllerRef = useRef<AbortController | null>(null)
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
    // C1…Cn by first appearance, the same in every column.
    const keys = new Map<string, string>()
    for (const name of STAGE_ORDER)
      for (const item of stage(name)?.items ?? [])
        if (!keys.has(item.chunk_id)) keys.set(item.chunk_id, `C${keys.size + 1}`)
    return {
      stage,
      keys,
      dense: ranks(stage('dense')?.items),
      keyword: ranks(stage('keyword')?.items),
      fusion: ranks(stage('fusion')?.items),
      budget: ranks(stage('budget')?.items),
    }
  }, [result])

  const rank = (map: Map<string, number>, chunkId: string) => {
    const r = map.get(chunkId)
    return r === undefined ? '–' : `#${r}`
  }

  return (
    <div className="space-y-6">
      <PageHeader title="Retrieval playground" />

      <form onSubmit={(e) => void run(e)} className="space-y-4">
        <div>
          <label htmlFor={`${id}-q`} className="mb-1 block font-medium">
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

        <fieldset className="flex flex-wrap items-end gap-x-4 gap-y-3">
          <legend className="mb-2 font-medium">Retrieval settings</legend>
          {NUMBER_FIELDS.map((f) => (
            <label key={f} className="w-36 text-small text-muted">
              {NUMBER_LABELS[f]}
              <input
                type="number"
                inputMode="numeric"
                value={numbers[f]}
                placeholder={result ? String(result.config[f]) : 'default'}
                onChange={(e) => setNumbers((prev) => ({ ...prev, [f]: e.target.value }))}
                className="field data mt-1"
              />
            </label>
          ))}
          {TOGGLES.map((t) => {
            const disabled = t === 'use_rrf' && !toggles.use_keyword
            return (
              <label key={t} className="flex items-center gap-2 py-2">
                <input
                  type="checkbox"
                  className="accent-text"
                  checked={toggles[t] && !disabled}
                  disabled={disabled}
                  onChange={(e) => setToggles((prev) => ({ ...prev, [t]: e.target.checked }))}
                />
                {TOGGLE_LABELS[t]}
              </label>
            )
          })}
        </fieldset>

        <div className="flex items-center gap-3">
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
        // Announced as one line below: a live region around the tables would read them all out.
        <div className="space-y-8">
          <p>
            <span className="text-muted">Results for: </span>
            {asked}
          </p>
          <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-4">
            <StageTable
              title="Semantic"
              stage={view.stage('dense')}
              chunks={result.chunks}
              keys={view.keys}
              digits={3}
            />
            <StageTable
              title="Keyword"
              stage={view.stage('keyword')}
              chunks={result.chunks}
              keys={view.keys}
              digits={3}
            />
            <StageTable
              title="Hybrid (RRF)"
              stage={view.stage('fusion')}
              chunks={result.chunks}
              keys={view.keys}
              digits={4}
              movement={(i) =>
                `dense ${rank(view.dense, i.chunk_id)} · keyword ${rank(view.keyword, i.chunk_id)}`
              }
            />
            <StageTable
              title="Reranked"
              stage={view.stage('rerank')}
              chunks={result.chunks}
              keys={view.keys}
              digits={2}
              movement={(i) => `hybrid ${rank(view.fusion, i.chunk_id)}`}
            />
          </div>

          <section aria-label="Final context">
            <h2 className="mb-2 font-medium">Final context</h2>
            {(view.stage('final')?.items.length ?? 0) === 0 ? (
              <p className="text-muted">No chunks reach the context.</p>
            ) : (
              <ol className="divide-y divide-divider border-y border-divider">
                {view.stage('final')!.items.map((item) => {
                  const chunk = result.chunks[item.chunk_id]
                  const inContext = view.budget.has(item.chunk_id)
                  const Icon = inContext ? CircleCheck : CircleMinus
                  return (
                    <li key={item.chunk_id} className="flex items-center gap-3 py-1.5">
                      <span className="data w-6 text-muted">{item.rank}</span>
                      <span className="data w-8">{view.keys.get(item.chunk_id)}</span>
                      <span className="min-w-0 flex-1 truncate" title={chunk.filename}>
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
            <h2 className="mb-2 font-medium">Timing</h2>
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
