import { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { formatScore, location, type PlaygroundChunk, type StageTrace, type TraceItem } from './api'

const FAILURE: Record<string, string> = {
  busy: 'Reranker busy: fused order kept.',
  load_failed: 'Reranker failed to load: fused order kept.',
  error: 'Reranker error: fused order kept.',
}

interface Props {
  title: string
  stage: StageTrace | undefined
  chunks: Record<string, PlaygroundChunk>
  keys: Map<string, string>
  digits: number
  movement?: (item: TraceItem) => string
}

/** One retrieval stage as a table. A row expands to the full chunk text (plain text only). */
export function StageTable({ title, stage, chunks, keys, digits, movement }: Props) {
  const [open, setOpen] = useState<string | null>(null)

  return (
    <section aria-label={title} className="min-w-0">
      <h2 className="mb-2 flex items-baseline gap-2 font-medium">
        {title}
        {stage?.ms != null && <span className="data text-muted">{stage.ms.toFixed(0)} ms</span>}
      </h2>
      {!stage || stage.status === 'skipped' ? (
        <p className="text-muted">Skipped</p>
      ) : (
        <>
          {stage.status === 'failed' && (
            <p role="note" className="mb-2 text-danger">
              {FAILURE[stage.reason ?? 'error'] ?? FAILURE.error}
            </p>
          )}
          {stage.items.length === 0 ? (
            <p className="text-muted">No matches</p>
          ) : (
            <table className="w-full table-fixed border-collapse text-left">
              <thead className="text-small text-muted">
                <tr className="border-b border-divider">
                  <th scope="col" className="w-9 py-1 font-normal">
                    #
                  </th>
                  <th scope="col" className="w-16 py-1 font-normal">
                    Score
                  </th>
                  <th scope="col" className="w-12 py-1 font-normal">
                    Chunk
                  </th>
                  <th scope="col" className="py-1 font-normal">
                    Source
                  </th>
                </tr>
              </thead>
              <tbody>
                {stage.items.map((item) => {
                  const chunk = chunks[item.chunk_id]
                  const expanded = open === item.chunk_id
                  return (
                    <Row
                      key={item.chunk_id}
                      item={item}
                      chunk={chunk}
                      chunkKey={keys.get(item.chunk_id) ?? '?'}
                      score={formatScore(item.score, digits)}
                      moved={movement?.(item)}
                      expanded={expanded}
                      onToggle={() => setOpen(expanded ? null : item.chunk_id)}
                    />
                  )
                })}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  )
}

interface RowProps {
  item: TraceItem
  chunk: PlaygroundChunk
  chunkKey: string
  score: string
  moved: string | undefined
  expanded: boolean
  onToggle: () => void
}

function Row({ item, chunk, chunkKey, score, moved, expanded, onToggle }: RowProps) {
  const Chevron = expanded ? ChevronDown : ChevronRight
  return (
    <>
      <tr className="border-b border-divider align-top">
        <td className="data py-1.5">{item.rank}</td>
        <td className="data py-1.5">{score}</td>
        <td className="data py-1.5">{chunkKey}</td>
        <td className="min-w-0 py-1">
          <button
            type="button"
            aria-expanded={expanded}
            onClick={onToggle}
            className="flex w-full min-w-0 cursor-pointer items-start gap-1 rounded-sm text-left hover:text-text"
          >
            <Chevron aria-hidden="true" className="mt-1 size-3.5 shrink-0 text-muted" />
            <span className="min-w-0">
              <span className="block truncate" title={chunk.filename}>
                {chunk.filename} <span className="data text-muted">{location(chunk)}</span>
              </span>
              <span className="block truncate text-small text-muted">{chunk.text}</span>
              {moved && <span className="data block text-muted">{moved}</span>}
            </span>
          </button>
        </td>
      </tr>
      {expanded && (
        <tr className="border-b border-divider">
          <td colSpan={4} className="py-2">
            <p className="max-h-80 overflow-y-auto rounded-sm bg-surface p-2 whitespace-pre-wrap">
              {chunk.text}
            </p>
          </td>
        </tr>
      )}
    </>
  )
}
