/** The DocIntel mark: a citation marker, [■]. Decorative: the name is always next to it. */
export function LogoMark({ className = 'size-5' }: { className?: string }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2.75"
      strokeLinecap="square"
      className={`shrink-0 text-accent ${className}`}
    >
      <path d="M8.5 4H5v16h3.5M15.5 4H19v16h-3.5" />
      <rect x="9.5" y="9.5" width="5" height="5" fill="currentColor" stroke="none" />
    </svg>
  )
}

/** The mark and product name, shared by the app shell and the login page at the same inset. */
export function Wordmark({ inset = true }: { inset?: boolean }) {
  return (
    <span
      className={`flex items-center gap-2 text-base font-semibold tracking-tight ${inset ? 'md:px-2' : ''}`}
    >
      <LogoMark />
      DocIntel
    </span>
  )
}

/** Same padding as the app shell's sidebar / top bar. */
export const SHELL_INSET = 'px-4 py-2 md:px-3 md:py-4'
