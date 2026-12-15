import { ApiError, apiFetch } from '../lib/api'

export type DocumentStatus = 'pending' | 'indexing' | 'ready' | 'failed'

export interface DocumentItem {
  id: string
  filename: string
  mime_type: string
  size_bytes: number
  page_count: number | null
  status: DocumentStatus
  error_message: string | null
  created_at: string
  updated_at: string
}

export async function listDocuments(signal?: AbortSignal): Promise<DocumentItem[]> {
  const res = await apiFetch('/api/documents', { signal })
  return (await res.json()) as DocumentItem[]
}

export async function uploadDocument(file: File): Promise<DocumentItem> {
  const form = new FormData()
  form.append('file', file)
  const res = await apiFetch('/api/documents', { method: 'POST', body: form })
  return (await res.json()) as DocumentItem
}

export async function deleteDocument(id: string): Promise<void> {
  try {
    await apiFetch(`/api/documents/${encodeURIComponent(id)}`, { method: 'DELETE' })
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return // already gone
    throw err
  }
}
