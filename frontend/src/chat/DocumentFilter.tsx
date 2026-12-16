import { useEffect, useRef, useState } from 'react'
import { ChevronDown } from 'lucide-react'
import type { DocumentItem } from '../documents/api'

interface Props {
  ready: DocumentItem[]
  selected: string[]
  onChange: (ids: string[]) => void
  onOpen: () => void
  /** Where the menu opens: above the control (chat's bottom bar) or below it. */
  placement?: 'above' | 'below'
}

/** "All documents" or "n selected"; a native <details> disclosure with checkboxes. */
export function DocumentFilter({ ready, selected, onChange, onOpen, placement = 'above' }: Props) {
  const ref = useRef<HTMLDetailsElement>(null)
  const [open, setOpen] = useState(false)

  useEffect(() => {
    if (!open) return
    const close = (focusSummary: boolean) => {
      if (ref.current) ref.current.open = false
      if (focusSummary) ref.current?.querySelector('summary')?.focus()
    }
    const onPointer = (e: PointerEvent) => {
      if (!ref.current?.contains(e.target as Node)) close(false)
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close(true)
    }
    document.addEventListener('pointerdown', onPointer)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      document.removeEventListener('keydown', onKey)
    }
  }, [open])

  function toggle(id: string, checked: boolean) {
    onChange(checked ? [...selected, id] : selected.filter((s) => s !== id))
  }

  return (
    <details
      ref={ref}
      className={placement === 'above' ? 'absolute' : 'relative'}
      onToggle={(e) => {
        const isOpen = e.currentTarget.open
        setOpen(isOpen)
        if (isOpen) onOpen()
      }}
    >
      <summary className="btn btn-ghost list-none px-2 text-small [&::-webkit-details-marker]:hidden">
        <span className="sr-only">Documents to search: </span>
        {selected.length > 0 ? `${selected.length} selected` : 'All documents'}
        <ChevronDown aria-hidden="true" className="size-3.5" />
      </summary>
      <fieldset
        className={`absolute left-0 z-10 ${placement === 'above' ? 'bottom-full mb-2' : 'top-full mt-2'} max-h-72 w-72 overflow-y-auto rounded-md border border-control bg-raised p-2`}
      >
        <legend className="float-left w-full px-2 pb-2 text-small text-muted">
          Search only these documents. With none selected, all ready documents are searched.
        </legend>
        {ready.map((doc) => (
          <label
            key={doc.id}
            className="flex cursor-pointer items-center gap-2 text-sm rounded-sm px-2 py-1 hover:bg-surface"
          >
            <input
              type="checkbox"
              className="accent-text"
              checked={selected.includes(doc.id)}
              onChange={(e) => toggle(doc.id, e.target.checked)}
            />
            <span className="truncate" title={doc.filename}>
              {doc.filename}
            </span>
          </label>
        ))}
        {selected.length > 0 && (
          <button
            type="button"
            className="btn btn-ghost mt-1 text-small"
            onClick={() => onChange([])}
          >
            Search all documents
          </button>
        )}
      </fieldset>
    </details>
  )
}
