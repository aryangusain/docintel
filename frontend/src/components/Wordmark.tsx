/** The product name, shared by the app shell and the login page so both sit at the same inset. */
export function Wordmark({ inset = true }: { inset?: boolean }) {
  return (
    <span className={`text-lg font-semibold tracking-tight ${inset ? 'md:px-2.5' : ''}`}>
      DocIntel
    </span>
  )
}

/** Same padding as the app shell's sidebar / top bar. */
export const SHELL_INSET = 'px-4 py-2 md:px-3 md:py-4'
