import {
  useCallback,
  useEffect,
  useId,
  useLayoutEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent,
} from 'react'
import { flushSync } from 'react-dom'
import { Link } from 'react-router-dom'
import { Square } from 'lucide-react'
import { listDocuments, type DocumentItem } from '../documents/api'
import { useMediaQuery } from '../lib/useMediaQuery'
import { Answer, type ToggleCitation } from './Answer'
import { useChat } from './context'
import { DocumentFilter } from './DocumentFilter'
import { SourcePanel } from './SourcePanel'
import type { QA } from './types'

export const MAX_QUESTION_CHARS = 1000 // mirrors the backend limit

// The conversation and the question box share one column so their edges always line up:
// the same width at the same font size (ch depends on it), and the same reserved scrollbar
// gutter, which the box also reserves although it never scrolls.
const COLUMN = 'mx-auto w-full max-w-[70ch] px-4 text-base sm:px-8'
const GUTTER = '[scrollbar-gutter:stable]'

// Generic sentence starters: a click fills the box for the user to finish, it never sends.
const STARTERS = [
  'What does the document say about ',
  'What are the steps to ',
  'What is the limit for ',
  'Who is responsible for ',
]

/** What the polite live region announces: one line per state change, not every token. */
function announcement(qa: QA | undefined): string {
  switch (qa?.status) {
    case 'searching':
      return 'Searching your documents…'
    case 'streaming':
      return 'Answering…'
    case 'done':
      return 'Answer complete.'
    case 'stopped':
      return 'Stopped.'
    case 'error':
      return qa.error ?? ''
    default:
      return ''
  }
}

export function ChatPage() {
  const { qas, busy, ask, stop } = useChat()
  const [question, setQuestion] = useState('')
  // null while loading; 'unknown' if the list could not be read (asking stays possible).
  const [ready, setReady] = useState<DocumentItem[] | 'unknown' | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [open, setOpen] = useState<{ qaId: string; n: number } | null>(null)
  const wide = useMediaQuery('(min-width: 1024px)')
  const atBottom = useRef(true)
  const scrollRef = useRef<HTMLDivElement>(null)
  const openerRef = useRef<HTMLElement | null>(null)
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const inputId = useId()

  const applyDocuments = useCallback((all: DocumentItem[]) => {
    const list = all.filter((d) => d.status === 'ready')
    setReady(list)
    // Drop choices that were deleted or are no longer ready.
    setSelected((prev) => prev.filter((id) => list.some((d) => d.id === id)))
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    listDocuments(controller.signal).then(applyDocuments, () => {
      if (!controller.signal.aborted) setReady((prev) => prev ?? 'unknown')
    })
    return () => controller.abort()
  }, [applyDocuments])

  function onScroll() {
    const el = scrollRef.current
    if (el) atBottom.current = el.scrollTop + el.clientHeight >= el.scrollHeight - 48
  }

  // Only the conversation scrolls. Follow the answer only when the user is at the bottom.
  useLayoutEffect(() => {
    const el = scrollRef.current
    if (el && atBottom.current) el.scrollTop = el.scrollHeight
  }, [qas])

  const closeSource = useCallback(() => {
    setOpen(null)
    if (openerRef.current?.isConnected) openerRef.current.focus() // back to the citation
  }, [])

  useEffect(() => {
    if (!open) return
    const onKey = (e: globalThis.KeyboardEvent) => {
      // The document filter menu handles its own Escape.
      if (e.key === 'Escape' && !(e.target as Element | null)?.closest?.('details[open]')) {
        closeSource()
      }
    }
    document.addEventListener('keydown', onKey)
    return () => document.removeEventListener('keydown', onKey)
  }, [open, closeSource])

  const noReadyDocs = Array.isArray(ready) && ready.length === 0
  const canAsk = !busy && !noReadyDocs && question.trim().length > 0

  function submit(event?: FormEvent) {
    event?.preventDefault()
    if (!canAsk) return
    atBottom.current = true
    ask(question.trim(), selected.length > 0 ? selected : null)
    setQuestion('')
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter adds a line; never while an IME is composing (229: Safari).
    if (event.key !== 'Enter' || event.shiftKey) return
    if (event.nativeEvent.isComposing || event.keyCode === 229) return
    event.preventDefault()
    submit()
  }

  function start(text: string) {
    flushSync(() => setQuestion(text)) // the value must be in place before the caret moves
    const box = inputRef.current
    if (!box) return
    box.focus()
    box.setSelectionRange(text.length, text.length)
  }

  const toggle =
    (qaId: string): ToggleCitation =>
    (n, opener) => {
      openerRef.current = opener
      if (open?.qaId === qaId && open.n === n) closeSource()
      else setOpen({ qaId, n })
    }
  const openCitation =
    open && qas.find((qa) => qa.id === open.qaId)?.citations.find((c) => c.n === open.n)

  return (
    <div className="relative flex h-full min-h-0">
      <section
        aria-labelledby="chat-heading"
        className="relative flex min-h-0 min-w-0 flex-1 flex-col"
      >
        <div
          ref={scrollRef}
          onScroll={onScroll}
          data-conversation=""
          className={`relative min-h-0 flex-1 overflow-y-auto ${GUTTER}`}
        >
          <div className={`${COLUMN} pt-6 pb-10 md:pt-8`}>
            <h1 id="chat-heading" className="text-title font-semibold">
              Chat
            </h1>

            <div className="mt-6 space-y-10">
              {qas.length === 0 &&
                (noReadyDocs ? (
                  <p className="text-muted">
                    You have no documents ready to search.{' '}
                    <Link to="/documents" className="text-info underline underline-offset-2">
                      Upload one on the Documents page
                    </Link>
                    .
                  </p>
                ) : (
                  ready !== null && (
                    <div>
                      <p className="text-muted">
                        Ask a question about your documents. Each answer lists the passages it
                        cites; select a citation to read the source.
                      </p>
                      <p id={`${inputId}-starters`} className="mt-6 text-small text-muted">
                        Start with
                      </p>
                      <ul
                        aria-labelledby={`${inputId}-starters`}
                        className="mt-2 flex flex-wrap gap-2"
                      >
                        {STARTERS.map((s) => (
                          <li key={s}>
                            <button
                              type="button"
                              className="btn text-body font-normal"
                              onClick={() => start(s)}
                            >
                              {s.trimEnd()}…
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )
                ))}
              {qas.map((qa) => (
                <Answer
                  key={qa.id}
                  qa={qa}
                  openN={open?.qaId === qa.id ? open.n : null}
                  inlinePanel={!wide}
                  onToggle={toggle(qa.id)}
                  onClose={closeSource}
                />
              ))}
            </div>
          </div>
        </div>

        <div aria-live="polite" className="sr-only">
          {announcement(qas[qas.length - 1])}
        </div>

        {/* Outside the scroll area, on a solid background: answers never run under it. */}
        <div className={`shrink-0 overflow-hidden bg-bg ${GUTTER}`}>
          <form onSubmit={submit} className={`${COLUMN} pt-2 pb-4`}>
            <div className="rounded-md border border-control bg-surface has-[textarea:focus-visible]:outline-2 has-[textarea:focus-visible]:outline-offset-2 has-[textarea:focus-visible]:outline-info">
              <label htmlFor={inputId} className="sr-only">
                Question
              </label>
              <textarea
                ref={inputRef}
                id={inputId}
                rows={2}
                maxLength={MAX_QUESTION_CHARS}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                onKeyDown={onKeyDown}
                disabled={noReadyDocs}
                placeholder="Ask about your documents…"
                aria-describedby={`${inputId}-hint`}
                className="block w-full resize-none bg-transparent px-3 py-2 placeholder:text-muted focus-visible:outline-none disabled:cursor-not-allowed"
              />
              <div className="flex items-center gap-2 border-t border-divider px-2 py-1.5">
                {Array.isArray(ready) && ready.length > 0 && (
                  <DocumentFilter
                    ready={ready}
                    selected={selected}
                    onChange={setSelected}
                    onOpen={() => void listDocuments().then(applyDocuments, () => {})}
                  />
                )}
                <span id={`${inputId}-hint`} className="ml-auto text-small text-muted">
                  <span className="sr-only">Enter sends, Shift+Enter adds a line. </span>
                  <span className="data">
                    {question.length}/{MAX_QUESTION_CHARS}
                  </span>
                </span>
                {busy ? (
                  <button type="button" className="btn" onClick={stop}>
                    <Square aria-hidden="true" className="size-3.5" />
                    Stop
                  </button>
                ) : (
                  <button type="submit" className="btn btn-primary" disabled={!canAsk}>
                    Ask
                  </button>
                )}
              </div>
            </div>
          </form>
        </div>
      </section>

      {wide && openCitation && (
        <aside className="h-full w-[400px] shrink-0 border-l border-divider bg-surface">
          <SourcePanel citation={openCitation} onClose={closeSource} docked />
        </aside>
      )}
    </div>
  )
}
