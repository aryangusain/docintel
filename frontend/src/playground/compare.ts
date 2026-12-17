import type { PlaygroundResult, StageName, StageTrace } from './api'

/** The four ranked stages compared side by side, in table order. */
export const RANKED: { stage: StageName; title: string; digits: number }[] = [
  { stage: 'dense', title: 'Semantic', digits: 3 },
  { stage: 'keyword', title: 'Keyword', digits: 3 },
  { stage: 'fusion', title: 'Hybrid', digits: 4 },
  { stage: 'rerank', title: 'Reranked', digits: 2 },
]

/**
 * One chunk in one stage. "absent": the stage ran but the chunk is not in its list. "off": the
 * stage did not run. "failed": it did not finish. Decided by the stage status first: a stage
 * that is off or failed can still carry items (the order it passed through), which are not its
 * own ranking and are never shown as one.
 */
export type Cell =
  | { kind: 'rank'; rank: number; score: number | null }
  | { kind: 'absent' }
  | { kind: 'off' }
  | { kind: 'failed' }

export interface Row {
  chunkId: string
  key: string // C1…Cn in row order
  cells: Cell[] // one per RANKED entry
  inContext: boolean // in the budget stage: the final context sent to the model
  dropped: boolean // in the final stage but dropped by the token budget
}

export function cellFor(stage: StageTrace | undefined, chunkId: string): Cell {
  if (!stage || stage.status === 'skipped') return { kind: 'off' }
  if (stage.status === 'failed') return { kind: 'failed' }
  const item = stage.items.find((i) => i.chunk_id === chunkId)
  return item ? { kind: 'rank', rank: item.rank, score: item.score } : { kind: 'absent' }
}

const rankOf = (cell: Cell) => (cell.kind === 'rank' ? cell.rank : Infinity)
// Sort keys in priority order: reranked, hybrid, semantic, keyword (RANKED indexes).
const SORT = [3, 2, 0, 1]

/**
 * Every chunk any stage names, ordered by reranked rank, then hybrid, semantic and keyword rank
 * (each from the API, never from a position), then chunk id: the same order on every render.
 */
export function compareRows(result: Pick<PlaygroundResult, 'stages'>): Row[] {
  const stage = (name: StageName) => result.stages.find((s) => s.stage === name)
  const ids = new Set<string>()
  for (const s of result.stages) for (const item of s.items) ids.add(item.chunk_id)
  const budget = new Set(stage('budget')?.items.map((i) => i.chunk_id))
  const final = new Set(stage('final')?.items.map((i) => i.chunk_id))

  const rows = [...ids].map((chunkId) => ({
    chunkId,
    cells: RANKED.map((r) => cellFor(stage(r.stage), chunkId)),
    inContext: budget.has(chunkId),
    dropped: final.has(chunkId) && !budget.has(chunkId),
  }))
  rows.sort((a, b) => {
    for (const i of SORT) {
      const d = rankOf(a.cells[i]) - rankOf(b.cells[i])
      if (d !== 0 && !Number.isNaN(d)) return d
    }
    return a.chunkId < b.chunkId ? -1 : a.chunkId > b.chunkId ? 1 : 0
  })
  return rows.map((r, i) => ({ ...r, key: `C${i + 1}` }))
}
