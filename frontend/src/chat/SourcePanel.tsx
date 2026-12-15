import { X } from 'lucide-react'
import { locationLabel, passageLines, type Citation } from './types'

export const PANEL_ID = 'source-panel'

interface Props {
  citation: Citation
  onClose: () => void
  /** Docked: fills the right column from 1024px. Otherwise an inline block under the answer. */
  docked: boolean
}

/** One cited chunk, in full. Only the passage scrolls; the header stays in place. */
export function SourcePanel({ citation, onClose, docked }: Props) {
  const location = locationLabel(citation)
  return (
    <section
      id={PANEL_ID}
      aria-labelledby={`${PANEL_ID}-title`}
      className={
        docked
          ? 'flex h-full min-h-0 flex-col'
          : 'flex flex-col rounded-md border border-divider bg-surface'
      }
    >
      <header className="flex shrink-0 items-start gap-3 border-b border-divider px-6 py-4">
        <div className="min-w-0 flex-1">
          <h2 id={`${PANEL_ID}-title`} className="text-small text-muted">
            Source {citation.n}
          </h2>
          <p className="font-medium break-all">{citation.filename}</p>
          {location && (
            <p className={citation.page_number !== null ? 'data text-muted' : 'text-muted'}>
              {location}
            </p>
          )}
        </div>
        <button
          type="button"
          className="btn btn-ghost -mt-1 -mr-2 px-1.5"
          aria-label="Close source"
          onClick={onClose}
        >
          <X aria-hidden="true" className="size-4" />
        </button>
      </header>
      {/* Phase 1 cannot tell which sentence supports the claim, so the whole passage is marked. */}
      <div
        tabIndex={0}
        role="region"
        aria-label={`Text of source ${citation.n}`}
        className={`relative min-h-0 overflow-y-auto p-6 ${docked ? 'flex-1' : 'max-h-[60vh]'}`}
      >
        <div className="space-y-2.5 border-l-2 border-evidence pl-4 text-[0.9375rem] leading-[1.7]">
          {passageLines(citation).map((line, i) => (
            <p key={i} className="whitespace-pre-wrap">
              {line}
            </p>
          ))}
        </div>
      </div>
    </section>
  )
}
