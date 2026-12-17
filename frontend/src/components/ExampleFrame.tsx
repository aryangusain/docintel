import { useId, type ReactNode } from 'react'

/**
 * The frame every labelled example shares (landing and login): an "Example" caption with an
 * optional hint, then the content in a panel. One family, no glows or gradients. The panel is
 * surface; on a surface band use tone="bg" so it stands out from the band.
 */
export function ExampleFrame({
  hint,
  tone = 'surface',
  children,
}: {
  hint?: ReactNode
  tone?: 'surface' | 'bg'
  children: ReactNode
}) {
  const id = useId()
  return (
    <figure aria-labelledby={id} className="w-full min-w-0">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 text-small text-muted">
        <figcaption id={id} className="font-medium">
          Example
        </figcaption>
        {hint && <p>{hint}</p>}
      </div>
      <div
        className={`mt-3 space-y-5 rounded-lg border border-divider p-5 sm:p-6 ${
          tone === 'bg' ? 'bg-bg' : 'bg-surface'
        }`}
      >
        {children}
      </div>
    </figure>
  )
}
