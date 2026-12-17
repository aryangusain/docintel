import type { ReactNode } from 'react'

interface Props {
  title: string
  /** id for aria-labelledby on the page's section */
  id?: string
  description?: ReactNode
  actions?: ReactNode
}

/** The one page header of the app pages: title, an optional line below, actions on the right. */
export function PageHeader({ title, id, description, actions }: Props) {
  return (
    <header className="mb-6 flex flex-wrap items-end justify-between gap-x-4 gap-y-2">
      <div className="min-w-0">
        <h1 id={id} className="text-title font-semibold tracking-tight">
          {title}
        </h1>
        {description && <p className="mt-0.5 text-muted">{description}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  )
}
