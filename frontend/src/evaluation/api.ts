import { ApiError, apiFetch, GENERIC_ERROR } from '../lib/api'

export type RunKind = 'retrieval' | 'answer'

export interface RunSummary {
  id: string
  kind: RunKind
  environment: string
  question_count: number
  created_at: string
  git_sha: string | null
  llm_model: string | null
}

/** A saved run. config and metrics are read through the accessors below, never trusted. */
export interface Run extends RunSummary {
  strategy: string
  dataset_version: string
  config: Record<string, unknown>
  metrics: Record<string, unknown>
}

export const MISSING = 'missing'

const isObj = (v: unknown): v is Record<string, unknown> =>
  !!v && typeof v === 'object' && !Array.isArray(v)

function isSummary(v: unknown): v is RunSummary {
  return (
    isObj(v) &&
    typeof v.id === 'string' &&
    (v.kind === 'retrieval' || v.kind === 'answer') &&
    typeof v.environment === 'string' &&
    typeof v.question_count === 'number' &&
    typeof v.created_at === 'string' &&
    (v.git_sha === null || typeof v.git_sha === 'string') &&
    (v.llm_model === null || typeof v.llm_model === 'string')
  )
}

function isRun(v: unknown): v is Run {
  return (
    isSummary(v) &&
    isObj(v) &&
    typeof v.dataset_version === 'string' &&
    isObj(v.config) &&
    isObj(v.metrics)
  )
}

async function readJson(res: Response): Promise<unknown> {
  try {
    return await res.json()
  } catch {
    throw new ApiError(res.status, GENERIC_ERROR)
  }
}

export async function listRuns(kind: RunKind, signal?: AbortSignal): Promise<RunSummary[]> {
  const body = await readJson(await apiFetch(`/api/eval/runs?kind=${kind}`, { signal }))
  if (!Array.isArray(body)) throw new ApiError(200, GENERIC_ERROR)
  return body.filter(isSummary).filter((r) => r.kind === kind)
}

export async function getRun(id: string, signal?: AbortSignal): Promise<Run> {
  const body = await readJson(
    await apiFetch(`/api/eval/runs/${encodeURIComponent(id)}`, { signal }),
  )
  if (!isRun(body)) throw new ApiError(200, GENERIC_ERROR)
  return body
}

/** The value at a key path, or undefined if any step is not an object. */
export function at(root: unknown, ...keys: string[]): unknown {
  let v = root
  for (const k of keys) {
    if (!isObj(v)) return undefined
    v = v[k]
  }
  return v
}

/** A finite number, or null for anything else (missing, null, string, NaN). */
export function num(v: unknown): number | null {
  return typeof v === 'number' && Number.isFinite(v) ? v : null
}

export function text(v: unknown): string | null {
  return typeof v === 'string' && v !== '' ? v : null
}

export function keysOf(v: unknown): string[] {
  return isObj(v) ? Object.keys(v) : []
}

export function fmt(v: unknown, digits = 3): string {
  const n = num(v)
  return n === null ? MISSING : n.toFixed(digits)
}

export function count(v: unknown): string {
  const n = num(v)
  return n === null ? MISSING : String(n)
}

export function fmtDate(v: unknown): string {
  const s = text(v)
  const d = s ? new Date(s) : null
  if (!d || Number.isNaN(d.getTime())) return MISSING
  return `${d.toISOString().slice(0, 16).replace('T', ' ')} UTC`
}
