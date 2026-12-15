import { useId, useState } from 'react'
import { citationMarker } from '../chat/marker'

/**
 * A static, labelled example of an answer and its source (not real data). It behaves like the
 * chat: [1] opens and closes the cited passage, marked by the evidence border.
 */
export function ExampleAnswer() {
  const [open, setOpen] = useState(true)
  const id = useId()
  return (
    <figure aria-labelledby={`${id}-caption`} className="w-full max-w-md">
      <figcaption id={`${id}-caption`} className="text-small text-muted">
        Example
      </figcaption>
      <div className="mt-3 rounded-md border border-divider bg-bg p-5">
        <p className="text-small text-muted">How long is the pump covered by the warranty?</p>
        <p className="mt-2 text-base leading-[1.7]">
          The pump is covered for 24 months from the date of purchase{' '}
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
        </p>
        {open && (
          <div id={id} className="mt-4 border-t border-divider pt-4">
            <p className="text-small text-muted">Source 1</p>
            <p className="font-medium">pump-manual.pdf</p>
            <p className="data text-muted">page 12</p>
            <p className="mt-3 border-l-2 border-evidence pl-3 text-[0.9375rem] leading-[1.7]">
              Section 7. Warranty. The manufacturer warrants the pump for 24 months from the date of
              purchase against defects in materials and workmanship.
            </p>
          </div>
        )}
      </div>
    </figure>
  )
}
