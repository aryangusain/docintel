import { useEffect, useId, useState, type ChangeEvent } from 'react'
import { errorText } from '../lib/api'
import { deleteDocument, listDocuments, uploadDocument, type DocumentItem } from './api'

// Mirrors the backend default (MAX_FILE_SIZE_MB); the backend stays authoritative. Checked here
// because when the server answers 413 early, browsers often report a network error instead.
export const MAX_FILE_MB = 5
export const POLL_MS = 2000
const MAX_POLL_MS = 30_000

const STATUS_LABEL: Record<DocumentItem['status'], string> = {
  pending: 'Waiting',
  indexing: 'Indexing',
  ready: 'Ready',
  failed: 'Failed',
}

const STATUS_STYLE: Record<DocumentItem['status'], string> = {
  pending: 'bg-canvas text-muted',
  indexing: 'bg-warn-soft text-warn',
  ready: 'bg-ok-soft text-ok',
  failed: 'bg-danger-soft text-danger',
}

const inProgress = (d: DocumentItem) => d.status === 'pending' || d.status === 'indexing'

function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

export function DocumentsPage() {
  const [docs, setDocs] = useState<DocumentItem[] | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [uploading, setUploading] = useState(false)
  const [deletingId, setDeletingId] = useState<string | null>(null)
  // Bumped after an upload or delete: restarts the poll loop with a fresh fetch.
  const [generation, setGeneration] = useState(0)
  const inputId = useId()

  useEffect(() => {
    const controller = new AbortController()
    let timer: number | undefined
    let failures = 0

    // The next poll is scheduled only after this one settles, so requests never overlap.
    async function poll() {
      try {
        const list = await listDocuments(controller.signal)
        setDocs(list)
        setListError(null)
        failures = 0
        if (!list.some(inProgress)) return
      } catch (err) {
        if (controller.signal.aborted) return
        setListError(errorText(err)) // keep the current list and try again
        failures += 1
      }
      timer = window.setTimeout(poll, Math.min(POLL_MS * 2 ** failures, MAX_POLL_MS))
    }

    void poll()
    return () => {
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [generation])

  async function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = '' // lets the same file be picked again
    if (!file) return
    setActionError(null)
    setNotice(null)
    if (file.size > MAX_FILE_MB * 1024 * 1024) {
      setActionError(`The file exceeds the ${MAX_FILE_MB} MB limit.`)
      return
    }
    setUploading(true)
    try {
      const doc = await uploadDocument(file)
      setNotice(`Uploaded ${doc.filename}. It can be searched once it is ready.`)
      setGeneration((g) => g + 1)
    } catch (err) {
      setActionError(errorText(err))
    } finally {
      setUploading(false)
    }
  }

  async function onDelete(doc: DocumentItem) {
    if (!window.confirm(`Delete ${doc.filename}? This cannot be undone.`)) return
    setActionError(null)
    setNotice(null)
    setDeletingId(doc.id)
    try {
      await deleteDocument(doc.id)
      setDocs((prev) => prev?.filter((d) => d.id !== doc.id) ?? prev)
      setNotice(`Deleted ${doc.filename}.`)
      setGeneration((g) => g + 1)
    } catch (err) {
      setActionError(errorText(err))
    } finally {
      setDeletingId(null)
    }
  }

  return (
    <section aria-labelledby="documents-heading">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 id="documents-heading" className="text-title font-semibold">
            Documents
          </h1>
          <p className="mt-1 text-muted">
            PDF, DOCX or TXT, up to {MAX_FILE_MB} MB each. Questions search the ready ones.
          </p>
        </div>
        <div>
          <input
            id={inputId}
            type="file"
            accept=".pdf,.docx,.txt"
            className="peer sr-only"
            onChange={onFile}
            disabled={uploading}
          />
          <label
            htmlFor={inputId}
            className="btn btn-primary peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-accent peer-disabled:cursor-not-allowed peer-disabled:opacity-60"
          >
            <svg aria-hidden="true" viewBox="0 0 16 16" className="size-4" fill="currentColor">
              <path d="M8 1.5 3.75 5.75l1.06 1.06L7.25 4.37V11h1.5V4.37l2.44 2.44 1.06-1.06L8 1.5ZM2.5 12.5V14h11v-1.5h-11Z" />
            </svg>
            {uploading ? 'Uploading…' : 'Upload a document'}
          </label>
        </div>
      </div>

      <div
        role="alert"
        className="mt-4 empty:hidden rounded-md bg-danger-soft px-3 py-2 text-danger"
      >
        {actionError}
      </div>
      <div role="status" className="mt-4 empty:hidden text-muted">
        {notice}
      </div>
      {listError && (
        <p className="mt-4 text-warn">
          {listError} {docs ? 'Showing the last list loaded. ' : ''}Retrying.
        </p>
      )}

      <div className="mt-6">
        {docs === null ? (
          listError ? null : (
            <p className="text-muted">Loading documents…</p>
          )
        ) : docs.length === 0 ? (
          <div className="rounded-lg border border-dashed border-control bg-paper px-6 py-10 text-center">
            <p className="font-medium">No documents yet</p>
            <p className="mt-1 text-muted">Upload a file to start asking questions about it.</p>
          </div>
        ) : (
          <div className="overflow-x-auto rounded-lg border border-line bg-paper">
            <table className="w-full text-left">
              <caption className="sr-only">Your documents</caption>
              <thead className="border-b border-line text-small text-muted">
                <tr>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Name
                  </th>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Size
                  </th>
                  <th scope="col" className="px-4 py-2 font-medium">
                    Status
                  </th>
                  <th scope="col" className="px-4 py-2">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {docs.map((doc) => (
                  <tr key={doc.id} className="border-b border-line last:border-b-0">
                    <td className="px-4 py-3 align-top">
                      <span className="font-medium break-all">{doc.filename}</span>
                      {doc.status === 'failed' && doc.error_message && (
                        <p className="mt-1 text-small text-danger">{doc.error_message}</p>
                      )}
                    </td>
                    <td className="px-4 py-3 align-top whitespace-nowrap text-muted tabular-nums">
                      {formatSize(doc.size_bytes)}
                    </td>
                    <td className="px-4 py-3 align-top">
                      <span
                        className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-small font-medium ${STATUS_STYLE[doc.status]}`}
                      >
                        <span
                          aria-hidden="true"
                          className={`size-1.5 rounded-full bg-current ${inProgress(doc) ? 'motion-safe:animate-pulse' : ''}`}
                        />
                        {STATUS_LABEL[doc.status]}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right align-top">
                      <button
                        type="button"
                        className="btn btn-danger"
                        onClick={() => onDelete(doc)}
                        disabled={deletingId === doc.id}
                        aria-label={`Delete ${doc.filename}`}
                      >
                        {deletingId === doc.id ? 'Deleting…' : 'Delete'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </section>
  )
}
