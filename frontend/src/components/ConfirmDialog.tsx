import { useId, useLayoutEffect, useRef, type ReactNode } from 'react'

interface ConfirmDialogProps {
  open: boolean
  title: string
  children: ReactNode
  confirmLabel: string
  busyLabel: string
  /** While true both buttons are disabled and Escape is ignored. */
  busy: boolean
  /** Shown inside the dialog, e.g. when the action failed. */
  error: string | null
  onConfirm: () => void
  onCancel: () => void
}

/** Modal confirmation on the native <dialog>: focus trap, inert page and Escape for free. */
export function ConfirmDialog({
  open,
  title,
  children,
  confirmLabel,
  busyLabel,
  busy,
  error,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  const ref = useRef<HTMLDialogElement>(null)
  const cancelRef = useRef<HTMLButtonElement>(null)
  const id = useId()

  // Layout effect: the dialog is closed before a caller moves focus after flushSync.
  useLayoutEffect(() => {
    const dialog = ref.current
    if (!dialog) return
    if (open && !dialog.open) {
      dialog.showModal()
      cancelRef.current?.focus() // the safe choice starts focused
    } else if (!open && dialog.open) {
      dialog.close()
    }
  }, [open])

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-body`}
      aria-busy={busy}
      className="m-auto w-[min(26rem,calc(100vw-2rem))] rounded-md border border-control bg-surface p-5 text-text backdrop:bg-black/70"
      onCancel={(event) => {
        // Escape: blocked while the action runs, otherwise the same as Cancel.
        event.preventDefault()
        if (!busy) onCancel()
      }}
      onClose={() => {
        // Browsers may close on a repeated Escape without a preventable cancel event.
        if (!open) return
        if (busy) ref.current?.showModal()
        else onCancel()
      }}
    >
      <h2 id={`${id}-title`} className="text-base font-semibold">
        {title}
      </h2>
      <div id={`${id}-body`} className="mt-2 text-muted">
        {children}
      </div>
      <p role="alert" className="mt-3 text-danger empty:hidden">
        {error}
      </p>
      <div className="mt-5 flex justify-end gap-2">
        <button ref={cancelRef} type="button" className="btn" onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <button type="button" className="btn btn-danger" onClick={onConfirm} disabled={busy}>
          {busy ? busyLabel : confirmLabel}
        </button>
      </div>
    </dialog>
  )
}
