import type { ReactNode } from 'react'
import { segmentAnswer } from './citations'
import { PANEL_ID, SourcePanel } from './SourcePanel'
import { sourceLabel, type Citation, type QA } from './types'

interface Props {
  qa: QA
  openN: number | null
  /** Render the open source under this answer (narrow screens). */
  inlinePanel: boolean
  onToggle: (n: number) => void
}

function CiteButton({
  citation,
  open,
  onToggle,
  children,
  className,
  labelled = false,
}: {
  citation: Citation
  open: boolean
  onToggle: (n: number) => void
  children: ReactNode
  className: string
  /** Only for the bare number, which needs the source named; list items read as shown. */
  labelled?: boolean
}) {
  return (
    <button
      type="button"
      className={`rounded-sm hover:underline ${className}`}
      aria-label={labelled ? `Source ${citation.n}: ${sourceLabel(citation)}` : undefined}
      aria-expanded={open}
      aria-controls={open ? PANEL_ID : undefined}
      onClick={() => onToggle(citation.n)}
    >
      {children}
    </button>
  )
}

/** One question and its answer. All text is rendered as React text nodes, never as HTML. */
export function Answer({ qa, openN, inlinePanel, onToggle }: Props) {
  const working = qa.status === 'searching' || qa.status === 'streaming'
  const done = qa.status === 'done'
  const open = qa.citations.find((c) => c.n === openN) ?? null

  return (
    <article className="border-t border-divider py-5 first:border-t-0 first:pt-2">
      <p className="font-medium whitespace-pre-wrap">{qa.question}</p>

      <div aria-busy={working} className="mt-2">
        {qa.status === 'searching' && <p className="text-muted">Searching your documents…</p>}
        {qa.text &&
          (qa.noContext ? (
            <p className="rounded-md border border-control px-3 py-2 whitespace-pre-wrap text-muted">
              {qa.text}
            </p>
          ) : (
            <p className="whitespace-pre-wrap">
              {done
                ? segmentAnswer(qa.text, qa.citations).map((seg, i) =>
                    seg.type === 'text' ? (
                      seg.text
                    ) : (
                      <CiteButton
                        key={i}
                        citation={seg.citation}
                        open={seg.citation.n === openN}
                        onToggle={onToggle}
                        className="data px-px text-evidence"
                        labelled
                      >
                        {seg.citation.n}
                      </CiteButton>
                    ),
                  )
                : qa.text}
            </p>
          ))}
      </div>

      {qa.truncated && <p className="mt-2 text-small text-muted">Answer cut short.</p>}
      {qa.status === 'stopped' && <p className="mt-2 text-small text-muted">Stopped.</p>}
      {qa.status === 'error' && <p className="mt-2 text-danger">{qa.error}</p>}

      {done &&
        !qa.noContext &&
        (qa.citations.length > 0 ? (
          <ul aria-label="Sources" className="mt-3 space-y-0.5 text-small">
            {qa.citations.map((c) => (
              <li key={c.n}>
                <CiteButton
                  citation={c}
                  open={c.n === openN}
                  onToggle={onToggle}
                  className="text-left text-muted hover:text-text"
                >
                  <span className="data text-evidence">[{c.n}]</span> {sourceLabel(c)}
                </CiteButton>
              </li>
            ))}
          </ul>
        ) : (
          <p className="mt-3 text-small text-muted">No sources cited</p>
        ))}

      {inlinePanel && open && (
        <div className="mt-3">
          <SourcePanel citation={open} onClose={() => onToggle(open.n)} />
        </div>
      )}
    </article>
  )
}
