import { Fragment, useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { formatScore, location, type PlaygroundChunk } from './api'
import { RANKED, type Cell, type Row } from './compare'

const SHOWN = 10

function RankCell({ cell }: { cell: Cell }) {
  switch (cell.kind) {
    case 'rank':
      return <span className="data">{cell.rank}</span>
    case 'absent':
      return <span className="data text-muted">–</span>
    case 'off':
      return <span className="text-muted">Off</span>
    case 'failed':
      return <span className="text-danger">Failed</span>
  }
}

function scoreText(cell: Cell, digits: number): string {
  switch (cell.kind) {
    case 'rank':
      return cell.score === null ? 'no score' : formatScore(cell.score, digits)
    case 'absent':
      return '– (not in this list)'
    case 'off':
      return 'Off'
    case 'failed':
      return 'Failed'
  }
}

function ContextLabel({ row }: { row: Row }) {
  if (row.inContext) return <span className="text-small text-success">In context</span>
  if (row.dropped) return <span className="text-small text-muted">Dropped by budget</span>
  return null
}

interface Props {
  rows: Row[]
  chunks: Record<string, PlaygroundChunk>
}

/**
 * One row per chunk, its rank in each stage side by side. A row expands to every stage's score,
 * the location and the full text (plain text only). Below md each row becomes a block whose rank
 * cells keep their stage name as a visible label.
 */
export function ComparisonTable({ rows, chunks }: Props) {
  const [open, setOpen] = useState<string | null>(null)
  const [all, setAll] = useState(false)
  const shown = all ? rows : rows.slice(0, SHOWN)

  return (
    <div>
      <table
        aria-label="Retrieval comparison"
        className="w-full text-left max-md:block md:table-fixed"
      >
        <colgroup>
          <col className="w-20" />
          <col />
          {RANKED.map((r) => (
            <col key={r.stage} className="w-24" />
          ))}
        </colgroup>
        <thead className="text-caption text-muted max-md:hidden">
          <tr className="border-b border-divider">
            <th scope="col" className="py-2 pr-2 font-medium">
              Chunk
            </th>
            <th scope="col" className="py-2 pr-2 font-medium">
              Source
            </th>
            {RANKED.map((r) => (
              <th key={r.stage} scope="col" className="py-2 pr-2 font-medium">
                {r.title}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="max-md:block">
          {shown.map((row) => {
            const chunk = chunks[row.chunkId]
            const expanded = open === row.chunkId
            const Chevron = expanded ? ChevronDown : ChevronRight
            const where = location(chunk)
            return (
              <Fragment key={row.chunkId}>
                <tr className="border-b border-divider align-top max-md:grid max-md:grid-cols-4 max-md:gap-x-2 max-md:gap-y-2 max-md:py-2">
                  <td className="py-2 pr-2 max-md:col-span-1 max-md:py-0">
                    <button
                      type="button"
                      aria-expanded={expanded}
                      aria-label={`Details for ${row.key}`}
                      onClick={() => setOpen(expanded ? null : row.chunkId)}
                      className="btn btn-ghost -ml-2 gap-1 px-2 py-0.5 text-text"
                    >
                      <Chevron aria-hidden="true" className="size-3.5 shrink-0 text-muted" />
                      <span className="data">{row.key}</span>
                    </button>
                  </td>
                  <td className="min-w-0 py-2 pr-2 max-md:col-span-3 max-md:py-0">
                    {/* Wraps instead of truncating: two documents never look the same. */}
                    <p className="break-words">{chunk.filename}</p>
                    {where && <p className="text-small break-words text-muted">{where}</p>}
                    {/* One line, cut by CSS; the slice only keeps the DOM small. */}
                    <p className="truncate text-small text-muted">
                      {chunk.text.slice(0, 400).replace(/\s+/g, ' ').trim()}
                    </p>
                    <ContextLabel row={row} />
                  </td>
                  {RANKED.map((r, i) => (
                    <td
                      key={r.stage}
                      data-label={r.title}
                      className="py-2 pr-2 max-md:py-0 max-md:before:block max-md:before:text-caption max-md:before:text-muted max-md:before:content-[attr(data-label)]"
                    >
                      <RankCell cell={row.cells[i]} />
                    </td>
                  ))}
                </tr>
                {expanded && (
                  <tr className="border-b border-divider max-md:block">
                    <td colSpan={6} className="pt-1 pb-3 max-md:block">
                      <div className="rounded-md bg-surface p-3">
                        <dl className="flex flex-wrap gap-x-6 gap-y-1">
                          {RANKED.map((r, i) => (
                            <div key={r.stage}>
                              <dt className="text-caption text-muted">{r.title} score</dt>
                              <dd className="data">{scoreText(row.cells[i], r.digits)}</dd>
                            </div>
                          ))}
                          <div>
                            <dt className="text-caption text-muted">Tokens</dt>
                            <dd className="data">{chunk.token_count}</dd>
                          </div>
                          {chunk.section && (
                            <div>
                              <dt className="text-caption text-muted">Section</dt>
                              <dd className="break-words">{chunk.section}</dd>
                            </div>
                          )}
                        </dl>
                        <p className="mt-3 max-h-80 overflow-y-auto whitespace-pre-wrap">
                          {chunk.text}
                        </p>
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
      {rows.length > SHOWN && (
        <button type="button" className="btn mt-3" onClick={() => setAll(!all)}>
          {all ? `Show top ${SHOWN}` : `Show all ${rows.length}`}
        </button>
      )}
    </div>
  )
}
