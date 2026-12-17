import { act, fireEvent, render, screen, within } from '@testing-library/react'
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
  fireEvent.change(screen.getByLabelText('Choose file'), { target: { files: [file] } })
}

describe('documents page', () => {
  it('shows the empty state', async () => {
    fetchMock.mockResolvedValue(jsonResponse([]))
    render(<DocumentsPage />)
    await flush()
    expect(screen.getByText(/No documents yet/)).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  it('shows the count only once the list has loaded, never a made-up 0', async () => {
    let finish!: (r: Response) => void
    fetchMock.mockReturnValue(new Promise((resolve) => (finish = resolve)))
    render(<DocumentsPage />)
    await flush()
    expect(screen.queryByText(/of 10 documents/)).not.toBeInTheDocument()
    finish(jsonResponse([doc('ready'), doc('failed', { id: 'd2', filename: 'b.pdf' })]))
    await flush()
    // Every status counts toward the limit, as in the backend; failed ones are called out.
    expect(screen.getByText(/2 of 10 documents/)).toHaveTextContent(
      'failed documents count toward the limit',
    )
  })

  it('blocks uploads at the limit and says why', async () => {
    const ten = Array.from({ length: 10 }, (_, i) =>
      doc('ready', { id: `d${i}`, filename: `f${i}.pdf` }),
    )
    fetchMock.mockResolvedValue(jsonResponse(ten))
    render(<DocumentsPage />)
    await flush()
    expect(screen.getByText(/10 of 10 documents/)).toBeInTheDocument()
    expect(screen.getByLabelText('Choose file')).toBeDisabled()
    expect(screen.getByText(/Delete one to upload another/)).toBeInTheDocument()
    const zone = screen.getByText('Drop a file here to upload').closest('div')!.parentElement!
    const file = new File(['x'], 'a.txt', { type: 'text/plain' })
    fireEvent.drop(zone, { dataTransfer: { files: [file], types: ['Files'] } })
    await flush()
    expect(calls('POST')).toHaveLength(0)
  })

  it('never invites a drop at the limit', async () => {
    const ten = Array.from({ length: 10 }, (_, i) =>
      doc('ready', { id: `d${i}`, filename: `f${i}.pdf` }),
    )
    fetchMock.mockResolvedValue(jsonResponse(ten))
    render(<DocumentsPage />)
    await flush()
    const zone = screen.getByText('Drop a file here to upload').closest('div')!.parentElement!
    const file = new File(['x'], 'a.txt', { type: 'text/plain' })
    fireEvent.dragEnter(zone, { dataTransfer: { types: ['Files'], files: [file] } })
    fireEvent.dragOver(zone, { dataTransfer: { types: ['Files'], files: [file] } })
    expect(screen.queryByText('Drop to upload')).not.toBeInTheDocument()
    expect(zone).not.toHaveClass('border-info')
    expect(zone).toHaveClass('border-dashed')
  })

  it('tells how to recover a failed document', async () => {
    fetchMock.mockResolvedValue(jsonResponse([doc('failed', { error_message: 'No text found.' })]))
    render(<DocumentsPage />)
    await flush()
    // The backend's reason first, then what to do.
    const hint = screen.getByText(/Delete it, then upload a corrected file or try again\./)
    expect(hint).toHaveTextContent(
      /^No text found\. Delete it, then upload a corrected file or try again\.$/,
    )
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
    expect(screen.getByRole('status')).toHaveTextContent('manual.pdf is ready to search.')
    expect(screen.getByText('Ready')).toBeInTheDocument()
  })

  describe('upload message', () => {
    async function uploadOne(next: DocumentItem[]) {
      fetchMock.mockResolvedValueOnce(jsonResponse([]))
      fetchMock.mockResolvedValueOnce(jsonResponse(doc('pending'), 201))
      fetchMock.mockResolvedValueOnce(jsonResponse([doc('pending')]))
      fetchMock.mockResolvedValue(jsonResponse(next))
      render(<DocumentsPage />)
      await flush()
      pick(new File(['hello'], 'manual.pdf'))
      await flush()
      expect(screen.getByRole('status')).toHaveTextContent(
        'Uploaded manual.pdf. It can be searched once it is ready.',
      )
      await advance(POLL_MS)
    }

    it('changes to "ready to search" when the document is ready', async () => {
      await uploadOne([doc('ready')])
      expect(screen.getByRole('status')).toHaveTextContent('manual.pdf is ready to search.')
    })

    it('clears when the document fails', async () => {
      await uploadOne([doc('failed', { error_message: 'No text found.' })])
      expect(screen.getByRole('status')).toBeEmptyDOMElement()
    })

    it('clears when the document is deleted elsewhere', async () => {
      await uploadOne([])
      expect(screen.getByRole('status')).toBeEmptyDOMElement()
    })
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

  function dialog() {
    return screen.getByRole('dialog', { hidden: true }) as HTMLDialogElement
  }

  async function openDelete(docs: DocumentItem[], name = 'manual.pdf') {
    fetchMock.mockResolvedValueOnce(jsonResponse(docs))
    render(<DocumentsPage />)
    await flush()
    fireEvent.click(screen.getByRole('button', { name: `Delete ${name}` }))
  }

  const two = [doc('ready'), doc('ready', { id: 'd2', filename: 'notes.txt' })]

  it('asks in a dialog, focused on Cancel; Cancel sends nothing', async () => {
    await openDelete([doc('ready')])
    const d = dialog()
    expect(d.open).toBe(true)
    expect(d).toHaveTextContent('Delete document?')
    expect(d).toHaveTextContent('manual.pdf')
    expect(d).toHaveTextContent("This can't be undone.")
    expect(screen.getByRole('button', { name: 'Cancel', hidden: true })).toHaveFocus()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel', hidden: true }))
    expect(d.open).toBe(false)
    expect(calls('DELETE')).toHaveLength(0)
    expect(screen.getByRole('button', { name: 'Delete manual.pdf' })).toHaveFocus()
  })

  it('cancels on Escape', async () => {
    await openDelete([doc('ready')])
    const escape = new Event('cancel', { cancelable: true })
    fireEvent(dialog(), escape)
    expect(dialog().open).toBe(false)
    expect(calls('DELETE')).toHaveLength(0)
  })

  it('disables both buttons and blocks Escape while deleting', async () => {
    await openDelete([doc('ready')])
    let finish: (r: Response) => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise((resolve) => (finish = resolve)))
    fetchMock.mockResolvedValue(jsonResponse([]))
    fireEvent.click(screen.getByRole('button', { name: 'Delete', hidden: true }))
    await flush()
    expect(screen.getByRole('button', { name: 'Cancel', hidden: true })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Deleting…', hidden: true })).toBeDisabled()
    const escape = new Event('cancel', { cancelable: true })
    fireEvent(dialog(), escape)
    expect(escape.defaultPrevented).toBe(true)
    expect(dialog().open).toBe(true)

    finish(new Response(null, { status: 204 }))
    await flush()
    expect(dialog().open).toBe(false)
  })

  it('shows a failure inside the dialog and keeps it open', async () => {
    await openDelete([doc('ready')])
    fetchMock.mockResolvedValueOnce(
      jsonResponse({ detail: 'Service temporarily unavailable. Try again later.' }, 503),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Delete', hidden: true }))
    await flush()
    expect(dialog().open).toBe(true)
    expect(within(dialog()).getByRole('alert', { hidden: true })).toHaveTextContent(
      'Service temporarily unavailable',
    )
    expect(screen.getByRole('button', { name: 'Cancel', hidden: true })).toBeEnabled()
    expect(screen.getByText('manual.pdf', { selector: 'td p' })).toBeInTheDocument()
  })

  it('deletes, treats 404 as already gone, and moves focus to the next row', async () => {
    await openDelete(two)
    fetchMock.mockResolvedValueOnce(jsonResponse({ detail: 'Document not found.' }, 404))
    fetchMock.mockResolvedValue(jsonResponse([two[1]]))
    fireEvent.click(screen.getByRole('button', { name: 'Delete', hidden: true }))
    await flush()
    expect(calls('DELETE')[0][0]).toBe('/api/documents/d1')
    expect(dialog().open).toBe(false)
    expect(screen.queryByRole('button', { name: 'Delete manual.pdf' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Delete notes.txt' })).toHaveFocus()
  })

  it('moves focus to the previous row, or to the upload control when none is left', async () => {
    await openDelete(two, 'notes.txt')
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    fetchMock.mockResolvedValueOnce(jsonResponse([two[0]]))
    fireEvent.click(screen.getByRole('button', { name: 'Delete', hidden: true }))
    await flush()
    expect(screen.getByRole('button', { name: 'Delete manual.pdf' })).toHaveFocus()

    fireEvent.click(screen.getByRole('button', { name: 'Delete manual.pdf' }))
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
    fetchMock.mockResolvedValue(jsonResponse([]))
    fireEvent.click(screen.getByRole('button', { name: 'Delete', hidden: true }))
    await flush()
    expect(screen.getByText(/No documents yet/)).toBeInTheDocument()
    expect(screen.getByLabelText('Choose file')).toHaveFocus()
  })

  it('uploads a dropped file and rejects several at once', async () => {
    fetchMock.mockResolvedValueOnce(jsonResponse([]))
    fetchMock.mockResolvedValueOnce(jsonResponse(doc('pending'), 201))
    fetchMock.mockResolvedValue(jsonResponse([doc('pending')]))
    render(<DocumentsPage />)
    await flush()
    const zone = screen.getByText('Drop a file here to upload').closest('div')!.parentElement!
    const file = new File(['hello'], 'manual.pdf')

    fireEvent.dragOver(zone, { dataTransfer: { types: ['Files'], files: [file] } })
    expect(screen.getByText('Drop to upload')).toBeInTheDocument()
    fireEvent.drop(zone, { dataTransfer: { types: ['Files'], files: [file, file] } })
    expect(screen.getByRole('alert')).toHaveTextContent('Drop one file at a time.')
    expect(calls('POST')).toHaveLength(0)

    fireEvent.drop(zone, { dataTransfer: { types: ['Files'], files: [file] } })
    await flush()
    expect(calls('POST')).toHaveLength(1)
    expect(screen.getByText('Waiting')).toBeInTheDocument()
  })
})
