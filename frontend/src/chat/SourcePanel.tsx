import { X } from 'lucide-react'
import type { Citation } from './types'

export const PANEL_ID = 'source-panel'

/** One cited chunk, in full. The same component opens beside the chat or under the answer. */
export function SourcePanel({ citation, onClose }: { citation: Citation; onClose: () => void }) {
  return (
    <section
      id={PANEL_ID}
      aria-label={`Source ${citation.n}`}
      className="flex max-h-full flex-col rounded-md border border-divider bg-surface p-4"
    >
      <div className="flex items-start gap-3">
        <span className="data pt-px text-evidence">[{citation.n}]</span>
        <div className="min-w-0 flex-1">
          <p className="font-medium break-all">{citation.filename}</p>
          {citation.page_number !== null ? (
            <p className="data text-muted">page {citation.page_number}</p>
          ) : (
            citation.section && <p className="text-small text-muted">{citation.section}</p>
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
      </div>
      {/* Phase 1 cannot tell which sentence supports the claim, so the whole passage is marked. */}
      <div
        tabIndex={0}
        role="region"
        aria-label={`Text of source ${citation.n}`}
        className="mt-3 max-h-[60vh] min-h-0 overflow-y-auto border-l-2 border-evidence pl-3 whitespace-pre-wrap"
      >
        {citation.snippet}
      </div>
    </section>
  )
}
