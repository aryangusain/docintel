import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ChatContext, type ChatState } from './context'
import { streamAnswer } from './stream'
import type { QA } from './types'

/**
 * Q&As of this visit. Lives in the protected layout, so an answer keeps streaming while the
 * user is on another page. Unmounting (logout, another user) aborts it; so does Stop.
 */
export function ChatProvider({ children }: { children: ReactNode }) {
  const [qas, setQas] = useState<QA[]>([])
  const [busy, setBusy] = useState(false)
  const controllerRef = useRef<AbortController | null>(null)

  useEffect(() => () => controllerRef.current?.abort(), [])

  const ask = useCallback((question: string, documentIds: string[] | null) => {
    if (controllerRef.current) return // one request at a time
    const controller = new AbortController()
    controllerRef.current = controller
    const id = crypto.randomUUID()
    setBusy(true)
    setQas((prev) => [
      ...prev,
      {
        id,
        question,
        text: '',
        status: 'searching',
        citations: [],
        abstain: null,
        unsupported: false,
        truncated: false,
        error: null,
      },
    ])
    const update = (patch: (qa: QA) => Partial<QA>) =>
      setQas((prev) => prev.map((qa) => (qa.id === id ? { ...qa, ...patch(qa) } : qa)))
    void streamAnswer(question, documentIds, controller.signal, update).finally(() => {
      if (controllerRef.current === controller) controllerRef.current = null
      setBusy(false)
    })
  }, [])

  const stop = useCallback(() => controllerRef.current?.abort(), [])

  const value = useMemo<ChatState>(() => ({ qas, busy, ask, stop }), [qas, busy, ask, stop])
  return <ChatContext value={value}>{children}</ChatContext>
}
