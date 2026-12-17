import { FileText } from 'lucide-react'
import { useId, useState } from 'react'
import { citationMarker } from '../chat/marker'

/**
 * A static, labelled example of an answer and its source (not real data), shared by the landing
 * and login pages. It behaves like the chat: [1] opens and closes the cited passage, marked by
 * the evidence border.
 */
export function ExampleAnswer() {
  const [open, setOpen] = useState(true)
  const id = useId()
  return (
    <figure aria-labelledby={`${id}-caption`} className="w-full">
      <div className="flex items-baseline justify-between gap-4 text-small text-muted">
        <figcaption id={`${id}-caption`} className="font-medium">
          Example
        </figcaption>
        <p>Select [1] to open or close the source.</p>
      </div>
      <div className="mt-3 space-y-5 rounded-lg border border-divider bg-surface p-5 sm:p-6">
        <p className="ml-auto w-fit max-w-[85%] rounded-md bg-raised px-4 py-2.5 text-reading">
          How long is the pump covered by the warranty?
        </p>
        <p className="text-reading">
          The pump is covered for 24 months from the date of{' '}
          {/* Keeps "purchase [1]." together: the marker never wraps onto its own line. */}
          <span className="whitespace-nowrap">
            purchase{' '}
            <button
              type="button"
              className={`${citationMarker(open)} hover:underline`}
              aria-label="Source 1: pump-manual.pdf, page 12"
              aria-expanded={open}
              aria-controls={id}
              onClick={() => setOpen(!open)}
            >
              [1]
            </button>
            .
          </span>
        </p>
        {open && (
          <div id={id} className="rounded-md border border-divider bg-bg p-4">
            <p className="text-small text-muted">Source 1</p>
            <p className="mt-1 flex items-center gap-2 font-medium">
              <FileText aria-hidden="true" className="size-4 shrink-0 text-muted" />
              pump-manual.pdf
              <span className="data font-normal text-muted">page 12</span>
            </p>
            <p className="mt-3 border-l-2 border-evidence pl-3 text-reading">
              Section 7. Warranty. The manufacturer warrants the pump for 24 months from the date of
              purchase against defects in materials and workmanship.
            </p>
          </div>
        )}
      </div>
    </figure>
  )
}
