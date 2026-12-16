import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { jsonResponse } from '../test/http'
import { makeSession, resetAuth } from '../test/supabaseMock'
import { SOURCE_FAILED, SOURCE_GONE, SourcePanel } from './SourcePanel'
import type { Citation } from './types'

vi.mock('../lib/supabase', () => import('../test/supabaseMock'))

const SIGNED = 'https://x.supabase.co/storage/v1/object/sign/documents/a.pdf?token=t'
const pdf: Citation = {
  n: 2,
  chunk_id: 'c7',
  document_id: 'd1',
  filename: 'manual.pdf',
  page_number: 4,
  section: null,
  snippet: 'Saved passage text.',
}
const docx: Citation = { ...pdf, filename: 'policy.docx', page_number: null, section: 'Leave' }

const fetchMock = vi.fn<typeof fetch>()
let linkCount = 0

beforeEach(() => {
  resetAuth(makeSession('user-1'))
  linkCount = 0
  fetchMock.mockImplementation(async (url) => {
    if (String(url).endsWith('/source-url')) {
      linkCount += 1
      return jsonResponse({ url: `${SIGNED}${linkCount}`, expires_in: 300 })
    }
    return jsonResponse({
      before: 'Before one.\nBefore two.',
      highlight: 'Cited.',
      after: 'After.',
    })
  })
  vi.stubGlobal('fetch', fetchMock)
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const urls = () => fetchMock.mock.calls.map(([url]) => String(url))

describe('SourcePanel', () => {
  it('links a PDF citation to its page in a new tab, without opener access', async () => {
    render(<SourcePanel citation={pdf} onClose={() => {}} docked />)
    const link = await screen.findByRole('link', { name: /Open page 4/ })
    expect(link).toHaveAttribute('href', `${SIGNED}1#page=4`)
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noopener noreferrer')
    expect(urls()).toEqual(['/api/documents/d1/source-url'])
    expect(screen.getByText('Saved passage text.')).toBeInTheDocument()
    link.focus()
    expect(link).toHaveFocus() // a normal, keyboard-reachable link
  })

  it('renews the link before it expires and stops when the panel closes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const { unmount } = render(<SourcePanel citation={pdf} onClose={() => {}} docked />)
    await screen.findByRole('link', { name: /Open page 4/ })
    await act(() => vi.advanceTimersByTimeAsync(240_000)) // 300 s link, renewed 60 s early
    await waitFor(() =>
      expect(screen.getByRole('link', { name: /Open page 4/ })).toHaveAttribute(
        'href',
        `${SIGNED}2#page=4`,
      ),
    )
    unmount()
    await act(() => vi.advanceTimersByTimeAsync(600_000))
    expect(linkCount).toBe(2)
  })

  it('keeps the saved passage and says so when the document was deleted', async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ detail: 'Document not found.' }, 404))
    render(<SourcePanel citation={pdf} onClose={() => {}} docked />)
    expect(await screen.findByRole('status')).toHaveTextContent(SOURCE_GONE)
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.getByText('Saved passage text.')).toBeInTheDocument()
  })

  it('rejects a link that is not https', async () => {
    fetchMock.mockImplementation(async () =>
      jsonResponse({ url: 'javascript:alert(1)', expires_in: 300 }),
    )
    render(<SourcePanel citation={pdf} onClose={() => {}} docked />)
    expect(await screen.findByRole('status')).toHaveTextContent(SOURCE_FAILED)
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
  })

  it('shows a DOCX chunk with its neighbors, marking only the cited chunk', async () => {
    render(<SourcePanel citation={docx} onClose={() => {}} docked />)
    const region = screen.getByRole('region', { name: 'Text of source 2' })
    const cited = await within(region).findByText('Cited.')
    expect(urls()).toEqual(['/api/documents/d1/chunks/c7/context'])
    expect(cited.parentElement).toHaveClass('border-evidence')
    for (const text of ['Before one.', 'Before two.', 'After.']) {
      const p = within(region).getByText(text)
      expect(p).toHaveClass('text-muted')
      expect(p.closest('.border-evidence')).toBeNull()
    }
    expect(region.querySelectorAll('.border-evidence')).toHaveLength(1)
    expect(screen.queryByText('Saved passage text.')).not.toBeInTheDocument()
  })

  it('falls back to the saved passage for a deleted DOCX', async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ detail: 'Document not found.' }, 404))
    render(<SourcePanel citation={docx} onClose={() => {}} docked />)
    expect(await screen.findByRole('status')).toHaveTextContent(SOURCE_GONE)
    expect(screen.getByText('Saved passage text.')).toBeInTheDocument()
  })

  it('renders hostile text as text', async () => {
    fetchMock.mockImplementation(async () =>
      jsonResponse({ before: '<img src=x onerror=alert(1)>', highlight: '<b>x</b>', after: '' }),
    )
    render(<SourcePanel citation={docx} onClose={() => {}} docked />)
    expect(await screen.findByText('<b>x</b>')).toBeInTheDocument()
    expect(document.querySelector('img')).toBeNull()
  })

  it('closes from its button', () => {
    const onClose = vi.fn()
    render(<SourcePanel citation={docx} onClose={onClose} docked />)
    fireEvent.click(screen.getByRole('button', { name: 'Close source' }))
    expect(onClose).toHaveBeenCalled()
  })
})
