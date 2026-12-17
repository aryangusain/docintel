import { ApiError, apiFetch, GENERIC_ERROR } from '../lib/api'

export type StageName = 'dense' | 'keyword' | 'fusion' | 'rerank' | 'dedup' | 'final' | 'budget'

export interface TraceItem {
  chunk_id: string
  rank: number
  score: number | null
  matched_terms?: number | null
}

export interface StageTrace {
  stage: StageName
  status: 'ok' | 'skipped' | 'failed'
  ms: number | null
  items: TraceItem[]
  reason?: 'busy' | 'load_failed' | 'error' | null
}

export interface PlaygroundChunk {
  filename: string
  page_number: number | null
  section: string | null
  text: string
  token_count: number
}

export const NUMBER_FIELDS = [
  'dense_candidates',
  'keyword_candidates',
  'rerank_candidates',
  'final_context_chunks',
  'rrf_k',
  'context_token_budget',
] as const
export const TOGGLES = ['use_keyword', 'use_rrf', 'use_rerank', 'use_dedup'] as const

export type NumberField = (typeof NUMBER_FIELDS)[number]
export type Toggle = (typeof TOGGLES)[number]
export type Overrides = Partial<Record<NumberField, number> & Record<Toggle, boolean>>
export type EffectiveConfig = Record<NumberField, number> & Record<Toggle, boolean>

export interface PlaygroundResult {
  config: EffectiveConfig
  embed_ms: number
  search_ms: number
  total_ms: number
  stages: StageTrace[]
  chunks: Record<string, PlaygroundChunk>
  top_score: number | null
  threshold: number
  would_abstain: boolean
}

const STAGES = new Set(['dense', 'keyword', 'fusion', 'rerank', 'dedup', 'final', 'budget'])
const isNum = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v)
const isNumOrNull = (v: unknown) => v === null || isNum(v)
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object'

function isStage(v: unknown): v is StageTrace {
  return (
    isObj(v) &&
    typeof v.stage === 'string' &&
    STAGES.has(v.stage) &&
    (v.status === 'ok' || v.status === 'skipped' || v.status === 'failed') &&
    isNumOrNull(v.ms) &&
    Array.isArray(v.items) &&
    v.items.every(
      (i) => isObj(i) && typeof i.chunk_id === 'string' && isNum(i.rank) && isNumOrNull(i.score),
    )
  )
}

function isChunk(v: unknown): v is PlaygroundChunk {
  return (
    isObj(v) &&
    typeof v.filename === 'string' &&
    typeof v.text === 'string' &&
    isNum(v.token_count) &&
    isNumOrNull(v.page_number) &&
    (v.section === null || typeof v.section === 'string')
  )
}

/** Runtime check of the response: a wrong shape is shown as a generic error, never rendered. */
export function isPlaygroundResult(v: unknown): v is PlaygroundResult {
  if (!isObj(v) || !isObj(v.config) || !isObj(v.chunks)) return false
  const { config, chunks } = v
  return (
    NUMBER_FIELDS.every((f) => isNum(config[f])) &&
    TOGGLES.every((t) => typeof config[t] === 'boolean') &&
    isNum(v.embed_ms) &&
    isNum(v.search_ms) &&
    isNum(v.total_ms) &&
    Array.isArray(v.stages) &&
    v.stages.every(isStage) &&
    Object.values(chunks).every(isChunk) &&
    // Every id a stage names has its chunk.
    v.stages.every((s: StageTrace) => s.items.every((i) => i.chunk_id in chunks)) &&
    isNumOrNull(v.top_score) &&
    isNum(v.threshold) &&
    typeof v.would_abstain === 'boolean'
  )
}

export function location(chunk: PlaygroundChunk): string {
  // Both when both exist, so two chunks from one file are easier to tell apart.
  return [chunk.page_number !== null && `p. ${chunk.page_number}`, chunk.section]
    .filter(Boolean)
    .join(' · ')
}

export function formatScore(score: number | null, digits: number): string {
  return score === null ? '–' : score.toFixed(digits)
}

export async function retrieve(
  question: string,
  documentIds: string[] | null,
  overrides: Overrides,
  signal?: AbortSignal,
): Promise<PlaygroundResult> {
  const res = await apiFetch('/api/playground/retrieve', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      question,
      ...(documentIds ? { document_ids: documentIds } : {}),
      retrieval: overrides,
    }),
    signal,
  })
  let body: unknown
  try {
    body = await res.json()
  } catch {
    throw new ApiError(res.status, GENERIC_ERROR)
  }
  if (!isPlaygroundResult(body)) throw new ApiError(res.status, GENERIC_ERROR)
  return body
}
