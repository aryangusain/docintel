import { FormattedAnswer } from './FormattedAnswer'
import { citationMarker } from './marker'
import { PANEL_ID, SourcePanel } from './SourcePanel'
import { sourceLabel, type Citation, type QA } from './types'

export type ToggleCitation = (n: number, opener: HTMLElement) => void

interface Props {
  qa: QA
  /** The open citation of this answer; only one is open in the whole conversation. */
  openN: number | null
  /** Render the open source under this answer (below 1024px). */
  inlinePanel: boolean
  onToggle: ToggleCitation
  onClose: () => void
}

/** One question and its answer. Only the answer is formatted; nothing is ever HTML. */
export function Answer({ qa, openN, inlinePanel, onToggle, onClose }: Props) {
  const working = qa.status === 'searching' || qa.status === 'streaming'
  const done = qa.status === 'done'
  const open = qa.citations.find((c) => c.n === openN) ?? null

  const citeButton = (c: Citation, key: string) => (
    <button
      key={key}
      type="button"
      className={`${citationMarker(c.n === openN)} hover:underline`}
      aria-label={`Source ${c.n}: ${sourceLabel(c)}`}
      aria-expanded={c.n === openN}
      aria-controls={c.n === openN ? PANEL_ID : undefined}
      onClick={(e) => onToggle(c.n, e.currentTarget)}
    >
      [{c.n}]
    </button>
  )

  return (
    <article>
      <h2 className="sr-only">Question</h2>
      <p className="ml-auto w-fit max-w-[80%] rounded-md bg-raised px-4 py-2.5 text-base leading-relaxed whitespace-pre-wrap">
        {qa.question}
      </p>

      <h2 className="sr-only">Answer</h2>
      {/* One spacing rule for whatever is present, so "Stopped." alone sits where text would. */}
      <div aria-busy={working} className="mt-4 space-y-4">
        {qa.status === 'searching' && <p className="text-muted">Searching your documents…</p>}
        {qa.text &&
          (qa.abstain ? (
            <p className="rounded-md border border-control px-3 py-2 whitespace-pre-wrap text-muted">
              {qa.text}
            </p>
          ) : (
            <FormattedAnswer
              text={qa.text}
              citations={done ? qa.citations : null}
              renderCite={citeButton}
            />
          ))}

        {qa.truncated && <p className="text-small text-muted">Answer cut short.</p>}
        {qa.status === 'stopped' && <p className="text-small text-muted">Stopped.</p>}
        {qa.status === 'error' && <p className="text-danger">{qa.error}</p>}

        {done &&
          !qa.abstain &&
          (qa.citations.length > 0 ? (
            <ul aria-label="Sources" className="space-y-1 text-small">
              {qa.citations.map((c) => (
                <li key={c.n}>
                  <button
                    type="button"
                    className="text-left text-muted hover:text-text"
                    aria-expanded={c.n === openN}
                    aria-controls={c.n === openN ? PANEL_ID : undefined}
                    onClick={(e) => onToggle(c.n, e.currentTarget)}
                  >
                    <span className={citationMarker(c.n === openN)}>[{c.n}]</span> {sourceLabel(c)}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            qa.unsupported && (
              <p className="text-small text-muted">
                No source supports this answer. Check it against your documents.
              </p>
            )
          ))}

        {inlinePanel && open && (
          <div>
            <SourcePanel citation={open} onClose={onClose} docked={false} />
          </div>
        )}
      </div>
    </article>
  )
}
