import { ExternalLink, FileText, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import {
  fetchSourceContext,
  fetchSourceLink,
  MIN_REFRESH_S,
  REFRESH_MARGIN_S,
  type SourceContext,
} from './source'
import { locationLabel, passageLines, type Citation } from './types'

export const PANEL_ID = 'source-panel'
export const SOURCE_GONE = 'The document was deleted; showing the saved passage.'
export const SOURCE_FAILED = 'The document could not be loaded; showing the saved passage.'

interface Props {
  citation: Citation
  onClose: () => void
  /** Docked: fills the right column from 1024px. Otherwise an inline block under the answer. */
  docked: boolean
}

type Loaded =
  | { kind: 'loading' }
  | { kind: 'gone' }
  | { kind: 'failed' }
  | { kind: 'link'; url: string }
  | { kind: 'context'; parts: SourceContext }

const lines = (text: string) => text.split(/\r\n|\r|\n/).filter((l) => l.trim() !== '')

/**
 * One cited chunk. PDFs get a link that opens the page in a new tab (a signed URL, renewed
 * while the panel is open); DOCX/TXT show the chunk with its neighbors. The saved passage
 * stays visible if the document is gone. Only the passage scrolls; the header stays in place.
 */
export function SourcePanel({ citation, onClose, docked }: Props) {
  const location = locationLabel(citation)
  const page = citation.page_number // only PDF chunks have pages
  const key = `${citation.document_id}/${citation.chunk_id}`
  // Keyed by citation, so a new citation starts as 'loading' without resetting state.
  const [state, setState] = useState<{ key: string; loaded: Loaded } | null>(null)
  const loaded: Loaded = state?.key === key ? state.loaded : { kind: 'loading' }
  const regionRef = useRef<HTMLDivElement>(null)
  const highlightRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    const setLoaded = (next: Loaded | ((l: Loaded) => Loaded)) =>
      setState((s) => {
        const prev: Loaded = s?.key === key ? s.loaded : { kind: 'loading' }
        return { key, loaded: typeof next === 'function' ? next(prev) : next }
      })
    const fail = () => {
      // A failed renewal keeps the current link: it is valid for another minute.
      if (!controller.signal.aborted) setLoaded((l) => (l.kind === 'link' ? l : { kind: 'failed' }))
    }
    const loadLink = async () => {
      try {
        const link = await fetchSourceLink(citation.document_id, controller.signal)
        if (controller.signal.aborted) return
        if (!link) return setLoaded({ kind: 'gone' })
        setLoaded({ kind: 'link', url: link.url })
        const seconds = Math.max(MIN_REFRESH_S, link.expiresIn - REFRESH_MARGIN_S)
        timer = window.setTimeout(() => void loadLink(), seconds * 1000)
      } catch {
        fail()
      }
    }
    const loadContext = async () => {
      try {
        const parts = await fetchSourceContext(
          citation.document_id,
          citation.chunk_id,
          controller.signal,
        )
        if (!controller.signal.aborted)
          setLoaded(parts ? { kind: 'context', parts } : { kind: 'gone' })
      } catch {
        fail()
      }
    }
    void (page !== null ? loadLink() : loadContext())
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [citation.document_id, citation.chunk_id, page, key])

  useEffect(() => {
    // Inside the passage only: scrollIntoView would also move the conversation.
    const region = regionRef.current
    const highlight = highlightRef.current
    if (loaded.kind === 'context' && region && highlight) {
      region.scrollTop = Math.max(0, highlight.offsetTop - 24)
    }
  }, [loaded.kind, state])

  const note =
    loaded.kind === 'gone' ? SOURCE_GONE : loaded.kind === 'failed' ? SOURCE_FAILED : null
  const paragraphs = (text: string, muted: boolean) =>
    lines(text).map((line, i) => (
      <p key={i} className={`whitespace-pre-wrap ${muted ? 'text-muted' : ''}`}>
        {line}
      </p>
    ))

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
          <p className="mt-1 flex items-start gap-2 font-medium">
            <FileText aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-muted" />
            <span className="min-w-0 break-all">{citation.filename}</span>
          </p>
          {location && (
            <p className={page !== null ? 'data text-muted' : 'text-muted'}>{location}</p>
          )}
          {page !== null && loaded.kind === 'link' && (
            <a
              className="btn mt-3"
              href={`${loaded.url}#page=${page}`}
              target="_blank"
              rel="noopener noreferrer"
            >
              Open page <span className="data">{page}</span>
              <ExternalLink aria-hidden="true" className="size-4" />
            </a>
          )}
          {page !== null && loaded.kind === 'loading' && (
            <p className="mt-3 text-small text-muted">Preparing the link…</p>
          )}
          {note && (
            <p role="status" className="mt-3 text-small text-muted">
              {note}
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
      <div
        ref={regionRef}
        tabIndex={0}
        role="region"
        aria-label={`Text of source ${citation.n}`}
        className={`relative min-h-0 overflow-y-auto p-6 ${docked ? 'flex-1' : 'max-h-[60vh]'}`}
      >
        <div className="space-y-2.5 text-[0.9375rem] leading-[1.7]">
          {loaded.kind === 'context' ? (
            <>
              {paragraphs(loaded.parts.before, true)}
              {/* The whole cited chunk is the evidence: the answer cites chunks, not sentences. */}
              <div ref={highlightRef} className="space-y-2.5 border-l-2 border-evidence pl-4">
                {paragraphs(loaded.parts.highlight, false)}
              </div>
              {paragraphs(loaded.parts.after, true)}
            </>
          ) : (
            <div className="space-y-2.5 border-l-2 border-evidence pl-4">
              {passageLines(citation).map((line, i) => (
                <p key={i} className="whitespace-pre-wrap">
                  {line}
                </p>
              ))}
            </div>
          )}
        </div>
      </div>
    </section>
  )
}
