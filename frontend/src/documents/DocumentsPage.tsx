import { useEffect, useId, useRef, useState, type ChangeEvent, type DragEvent } from 'react'
import { flushSync } from 'react-dom'
import { CircleAlert, CircleCheck, Clock, LoaderCircle, Trash2, Upload } from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { errorText } from '../lib/api'
import { deleteDocument, listDocuments, uploadDocument, type DocumentItem } from './api'
import { PageHeader } from '../components/PageHeader'

// Mirrors the backend default (MAX_FILE_SIZE_MB); the backend stays authoritative. Checked here
// because when the server answers 413 early, browsers often report a network error instead.
export const MAX_FILE_MB = 5
export const POLL_MS = 2000
const MAX_POLL_MS = 30_000

const STATUS: Record<
  DocumentItem['status'],
  { label: string; Icon: LucideIcon; className: string }
> = {
  pending: { label: 'Waiting', Icon: Clock, className: 'text-muted' },
  indexing: {
    label: 'Indexing',
    Icon: LoaderCircle,
    className: 'text-info [&>svg]:motion-safe:animate-[spin_1.6s_linear_infinite]',
  },
  ready: { label: 'Ready', Icon: CircleCheck, className: 'text-success' },
  failed: { label: 'Failed', Icon: CircleAlert, className: 'text-danger' },
}

const TYPE_LABEL: Record<string, string> = {
  'application/pdf': 'PDF',
  'application/vnd.openxmlformats-officedocument.wordprocessingml.document': 'DOCX',
  'text/plain': 'TXT',
}

const inProgress = (d: DocumentItem) => d.status === 'pending' || d.status === 'indexing'

function formatSize(bytes: number): string {
  if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`
}

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })

function typeLabel(doc: DocumentItem): string {
  return TYPE_LABEL[doc.mime_type] ?? doc.filename.split('.').pop()?.toUpperCase() ?? ''
}

export function DocumentsPage() {
  const [docs, setDocs] = useState<DocumentItem[] | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  const [uploadError, setUploadError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  // The last upload: its message follows the document's status until another message replaces it.
  const [uploaded, setUploaded] = useState<DocumentItem | null>(null)
  const [uploading, setUploading] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [toDelete, setToDelete] = useState<DocumentItem | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState<string | null>(null)
  // Bumped after an upload or delete: restarts the poll loop with a fresh fetch.
  const [generation, setGeneration] = useState(0)
  const inputRef = useRef<HTMLInputElement>(null)
  const deleteButtons = useRef(new Map<string, HTMLButtonElement>())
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

  async function upload(file: File) {
    setUploadError(null)
    setNotice(null)
    setUploaded(null)
    if (file.size > MAX_FILE_MB * 1024 * 1024) {
      setUploadError(`The file exceeds the ${MAX_FILE_MB} MB limit.`)
      return
    }
    setUploading(true)
    try {
      const doc = await uploadDocument(file)
      setUploaded(doc)
      setDocs((prev) => [doc, ...(prev ?? []).filter((d) => d.id !== doc.id)])
      setGeneration((g) => g + 1)
    } catch (err) {
      setUploadError(errorText(err))
    } finally {
      setUploading(false)
    }
  }

  function onFile(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0]
    event.target.value = '' // lets the same file be picked again
    if (file) void upload(file)
  }

  function onDragOver(event: DragEvent<HTMLElement>) {
    if (!event.dataTransfer.types.includes('Files')) return
    event.preventDefault() // allows the drop
    if (!uploading) setDragging(true)
  }

  function onDragLeave(event: DragEvent<HTMLElement>) {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setDragging(false)
  }

  function onDrop(event: DragEvent<HTMLElement>) {
    event.preventDefault()
    setDragging(false)
    if (uploading) return
    const files = event.dataTransfer.files
    if (files.length > 1) {
      setNotice(null)
      setUploaded(null)
      setUploadError('Drop one file at a time.')
    } else if (files[0]) {
      void upload(files[0])
    }
  }

  function openDelete(doc: DocumentItem) {
    setDeleteError(null)
    setToDelete(doc)
  }

  function cancelDelete() {
    const id = toDelete?.id
    setToDelete(null)
    if (id) deleteButtons.current.get(id)?.focus()
  }

  async function confirmDelete() {
    if (!toDelete) return
    const doc = toDelete
    setDeleting(true)
    setDeleteError(null)
    try {
      await deleteDocument(doc.id)
    } catch (err) {
      setDeleteError(errorText(err))
      setDeleting(false)
      return
    }
    // The row and its button are gone: focus the next row's Delete, else the previous, else upload.
    // Picked from the latest list inside the updater: a poll may have changed it meanwhile.
    let neighbour: DocumentItem | undefined
    flushSync(() => {
      setDocs((prev) => {
        if (!prev) return prev
        const index = prev.findIndex((d) => d.id === doc.id)
        if (index >= 0) neighbour = prev[index + 1] ?? prev[index - 1]
        return prev.filter((d) => d.id !== doc.id)
      })
      setToDelete(null)
      setDeleting(false)
      setNotice(`Deleted ${doc.filename}.`)
      setUploaded(null)
      setUploadError(null)
    })
    ;(neighbour ? deleteButtons.current.get(neighbour.id) : inputRef.current)?.focus()
    setGeneration((g) => g + 1)
  }

  const empty = docs !== null && docs.length === 0
  const uploadedStatus = uploaded && docs?.find((d) => d.id === uploaded.id)?.status
  const message = !uploaded
    ? notice
    : uploadedStatus === 'ready'
      ? `${uploaded.filename} is ready to search.`
      : uploadedStatus === 'pending' || uploadedStatus === 'indexing'
        ? `Uploaded ${uploaded.filename}. It can be searched once it is ready.`
        : null // failed or deleted: the upload message clears

  return (
    <section aria-labelledby="documents-heading">
      <PageHeader id="documents-heading" title="Documents" />

      <div
        onDragEnter={onDragOver}
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        className={`flex min-h-20 flex-wrap items-center gap-x-4 gap-y-2 rounded-md border px-4 py-3 transition-colors duration-150 ${
          dragging ? 'border-info bg-raised' : 'border-dashed border-control bg-surface'
        }`}
      >
        <Upload aria-hidden="true" className="size-5 text-muted" />
        <div className="mr-auto">
          <p className="font-medium">
            {dragging ? 'Drop to upload' : 'Drop a file here to upload'}
          </p>
          <p className="text-small text-muted">PDF, DOCX or TXT, up to {MAX_FILE_MB} MB.</p>
        </div>
        <input
          ref={inputRef}
          id={inputId}
          type="file"
          accept=".pdf,.docx,.txt"
          className="peer sr-only"
          onChange={onFile}
          disabled={uploading}
        />
        <label
          htmlFor={inputId}
          className="btn btn-primary peer-focus-visible:outline-2 peer-focus-visible:outline-offset-2 peer-focus-visible:outline-info peer-disabled:cursor-not-allowed peer-disabled:opacity-55"
        >
          {uploading ? 'Uploading…' : 'Choose file'}
        </label>
      </div>

      <p role="alert" className="mt-3 text-danger empty:hidden">
        {uploadError}
      </p>
      <p role="status" className="mt-3 text-muted empty:hidden">
        {message}
      </p>
      {listError && (
        <p className="mt-3 text-danger">
          {listError} {docs ? 'Showing the last list loaded. ' : ''}Retrying.
        </p>
      )}

      {docs === null && !listError && <p className="mt-6 text-muted">Loading documents…</p>}
      {empty && (
        <p className="mt-6 text-muted">No documents yet. Files you upload are listed here.</p>
      )}

      {docs !== null && docs.length > 0 && (
        <div className="relative mt-6 overflow-x-auto rounded-md border border-divider">
          <table className="w-full min-w-[40rem] table-fixed text-left">
            <caption className="sr-only">Your documents</caption>
            <colgroup>
              <col className="w-16" />
              <col />
              <col className="w-24" />
              <col className="w-28" />
              <col className="w-32" />
              <col className="w-14" />
            </colgroup>
            <thead className="bg-surface text-small text-muted">
              <tr>
                <th scope="col" className="px-3 py-2 font-medium">
                  Type
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Name
                </th>
                <th scope="col" className="px-3 py-2 text-right font-medium">
                  Size
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Status
                </th>
                <th scope="col" className="px-3 py-2 font-medium">
                  Added
                </th>
                <th scope="col" className="px-3 py-2">
                  <span className="sr-only">Delete</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {docs.map((doc) => {
                const status = STATUS[doc.status]
                return (
                  <tr key={doc.id} className="border-t border-divider">
                    <td className="data px-3 py-2 align-top text-muted">{typeLabel(doc)}</td>
                    <td className="px-3 py-2 align-top">
                      <p className="truncate" title={doc.filename}>
                        {doc.filename}
                      </p>
                      {doc.status === 'failed' && doc.error_message && (
                        <p className="mt-0.5 text-small text-danger">{doc.error_message}</p>
                      )}
                    </td>
                    <td className="data px-3 py-2 text-right align-top text-muted">
                      {formatSize(doc.size_bytes)}
                    </td>
                    <td className="px-3 py-2 align-top">
                      <span className={`inline-flex items-center gap-1.5 ${status.className}`}>
                        <status.Icon aria-hidden="true" className="size-4 shrink-0" />
                        {status.label}
                      </span>
                    </td>
                    <td className="data px-3 py-2 align-top text-muted">
                      <time dateTime={doc.created_at}>
                        {dateFormat.format(new Date(doc.created_at))}
                      </time>
                    </td>
                    <td className="px-1 py-1 text-right align-top">
                      <button
                        ref={(el) => {
                          if (el) deleteButtons.current.set(doc.id, el)
                          else deleteButtons.current.delete(doc.id)
                        }}
                        type="button"
                        className="btn btn-ghost px-2"
                        onClick={() => openDelete(doc)}
                        aria-label={`Delete ${doc.filename}`}
                        title="Delete"
                      >
                        <Trash2 aria-hidden="true" className="size-4" />
                      </button>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmDialog
        open={toDelete !== null}
        title="Delete document?"
        confirmLabel="Delete"
        busyLabel="Deleting…"
        busy={deleting}
        error={deleteError}
        onConfirm={() => void confirmDelete()}
        onCancel={cancelDelete}
      >
        <p className="break-all text-text">{toDelete?.filename}</p>
        <p className="mt-1">This can&apos;t be undone.</p>
      </ConfirmDialog>
    </section>
  )
}
