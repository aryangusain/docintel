import { createContext, useContext } from 'react'
import type { QA } from './types'

export interface ChatState {
  qas: QA[]
  busy: boolean
  ask: (question: string, documentIds: string[] | null) => void
  stop: () => void
}

export const ChatContext = createContext<ChatState | null>(null)

export function useChat(): ChatState {
  const chat = useContext(ChatContext)
  if (!chat) throw new Error('useChat must be used inside ChatProvider')
  return chat
}
