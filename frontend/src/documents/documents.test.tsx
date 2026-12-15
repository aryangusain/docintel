import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'
import type { DocumentItem } from './api'
import { DocumentsPage, MAX_FILE_MB, POLL_MS } from './DocumentsPage'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

const fetchMock = vi.fn<typeof fetch>()

function doc(status: DocumentItem['status'], extra: Partial<DocumentItem> = {}): DocumentItem {
  return {
    id: 'd1',
    filename: 'manual.pdf',
    mime_type: 'application/pdf',
    size_bytes: 2048,
    page_count: 3,
    status,
    error_message: null,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    ...extra,
  }
}

const calls = (method: string) =>
  fetchMock.mock.calls.filter(([, init]) => (init?.method ?? 'GET') === method)

/** Lets pending promises and React updates settle without real waiting. */
const flush = () => act(() => vi.advanceTimersByTimeAsync(0))
const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))

beforeEach(() => {
  vi.useFakeTimers()
  resetAuth(makeSession())
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  fetchMock.mockReset()
})

function pick(file: File) {
  fireEvent.change(screen.getByLabelText('Upload a document'), { target: { files: [file] } })
}

describe('documents page', () => {
  it('shows the empty state', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))
    render(<DocumentsPage />)
    await flush()
    expect(screen.getByText('No documents yet')).toBeInTheDocument()
  })

  it('shows a failed document with its error and a text status', async () => {
    fetchMock.mockResolvedValue(jsonResponse([doc('failed', { error_message: 'No text found.' })]))
    render(<DocumentsPage />)
    await flush()
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('No text found.')).toBeInTheDocument()
  })

  it.each([
    [403, 'You can keep at most 10 documents.'],
    [409, 'This file is already in your library.'],
    [413, 'The file exceeds the 5 MB limit.'],
    [415, 'Only PDF, DOCX and TXT files are supported.'],
    [422, 'The PDF has no extractable text.'],
    [503, 'Service temporarily unavailable. Try again later.'],
  ])('shows the backend message for %i', async (status, detail) => {
    fetchMock.mockResolvedValueOnce(jsonResponse([]))
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail, document_id: 'x' }, status))
    render(<DocumentsPage />)
    await flush()
    pick(new File(['hello'], 'a.pdf', { type: 'application/pdf' }))
    await flush()
    expect(screen.getByRole('alert')).toHaveTextContent(detail)
  })

  it('rejects an oversized file before sending it', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))
    render(<DocumentsPage />)
    await flush()
    const big = new File(['x'], 'big.pdf')
    Object.defineProperty(big, 'size', { value: MAX_FILE_MB * 1024 * 1024 + 1 })
    pick(big)
    await flush()
    expect(screen.getByRole('alert')).toHaveTextContent(`exceeds the ${MAX_FILE_MB} MB limit`)
    expect(calls('POST')).toHaveLength(0)
  })

  it('uploads and refreshes the list', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([]))
    fetchMock.mockResolvedValueOnce(jsonResponse(doc('pending'), 201))
    fetchMock.mockResolvedValue(jsonResponse([doc('ready')]))
    render(<DocumentsPage />)
    await flush()
    pick(new File(['hello'], 'manual.pdf'))
    await flush()
    const body = calls('POST')[0][1]?.body as FormData
    expect((body.get('file') as File).name).toBe('manual.pdf')
    expect(screen.getByRole('status')).toHaveTextContent('Uploaded manual.pdf')
    expect(screen.getByText('Ready')).toBeInTheDocument()
  })

  it('polls while a document is in progress and stops when ready', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse([doc('pending')]))
      .mockResolvedValueOnce(jsonResponse([doc('indexing')]))
      .mockResolvedValueOnce(jsonResponse([doc('ready')]))
    render(<DocumentsPage />)
    await flush()
    expect(screen.getByText('Waiting')).toBeInTheDocument()
    await advance(POLL_MS)
    expect(screen.getByText('Indexing')).toBeInTheDocument()
    await advance(POLL_MS)
    expect(screen.getByText('Ready')).toBeInTheDocument()
    await advance(POLL_MS * 10)
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('never overlaps polls: the next one waits for the previous to finish', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([doc('pending')]))
    fetchMock.mockImplementationOnce(
      () => new Promise((resolve) => setTimeout(() => resolve(jsonResponse([doc('ready')])), 5000)),
    )
    render(<DocumentsPage />)
    await flush()
    await advance(POLL_MS) // second poll starts and hangs for 5 s
    await advance(POLL_MS * 2)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    await advance(5000)
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('keeps the current list when a poll fails, then tries again', async () => {
    fetchMock
      .mockResolvedValueOnce(jsonResponse([doc('indexing')]))
      .mockResolvedValueOnce(jsonResponse({ detail: 'Service temporarily unavailable.' }, 503))
      .mockResolvedValueOnce(jsonResponse([doc('ready')]))
    render(<DocumentsPage />)
    await flush()
    await advance(POLL_MS)
    expect(screen.getByText('Indexing')).toBeInTheDocument()
    expect(screen.getByText(/Showing the last list loaded/)).toBeInTheDocument()
    await advance(POLL_MS * 2) // one failure doubles the wait
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.queryByText(/Showing the last list loaded/)).not.toBeInTheDocument()
  })

  it('stops polling on unmount', async () => {
    fetchMock.mockResolvedValue(jsonResponse([doc('pending')]))
    const { unmount } = render(<DocumentsPage />)
    await flush()
    unmount()
    await advance(POLL_MS * 5)
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('asks before deleting; cancel sends nothing', async () => {
    fetchMock.mockResolvedValue(jsonResponse([doc('ready')]))
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(<DocumentsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Delete manual.pdf' }))
    expect(confirm).toHaveBeenCalledOnce()
    expect(calls('DELETE')).toHaveLength(0)
  })

  it('deletes after confirmation and treats 404 as already gone', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([doc('ready')]))
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Document not found.' }, 404))
    fetchMock.mockResolvedValue(jsonResponse([]))
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    render(<DocumentsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: 'Delete manual.pdf' }))
    await flush()
    expect(calls('DELETE')[0][0]).toBe('/api/documents/d1')
    expect(screen.queryByRole('alert')).toBeEmptyDOMElement()
    expect(screen.getByText('No documents yet')).toBeInTheDocument()
  })
})
