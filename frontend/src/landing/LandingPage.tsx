import { Link } from 'react-router-dom'
import { useAuth } from '../auth/context'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { Wordmark } from '../components/Wordmark'
import { MAX_FILE_MB } from '../documents/DocumentsPage'
import { githubUrl } from '../lib/env'

const MAX_PDF_PAGES = 50 // mirrors the backend default (MAX_PDF_PAGES)

const STEPS = [
  ['Upload a file', 'Add a PDF, Word or text file to your library and it is indexed for search.'],
  ['Ask a question', 'Type a question in plain language and the answer appears as it is written.'],
  [
    'Open the source and check it',
    'Click a citation to read the full passage the answer is based on.',
  ],
] as const

const CHECKS = [
  'Citations are built from the retrieved passages, not written by the model.',
  'If nothing relevant is found, it is told to say so instead of guessing.',
  'Text inside your files is treated as data, never as instructions.',
]

/**
 * Sign-in dependent actions. While the session loads, an empty slot of the same height keeps
 * the layout still and never shows the wrong buttons.
 */
function Actions({ where }: { where: 'header' | 'hero' }) {
  const auth = useAuth()
  if (auth.status === 'loading') return <div aria-hidden="true" className="h-[2.125rem]" />
  if (auth.status === 'signedIn') {
    return (
      <Link to="/documents" className="btn btn-primary">
        Open DocIntel
      </Link>
    )
  }
  return (
    <div className="flex items-center gap-2">
      {where === 'header' && (
        <Link to="/login" className="btn btn-ghost">
          Log in
        </Link>
      )}
      <Link to="/login?mode=signup" className="btn btn-primary">
        Create account
      </Link>
    </div>
  )
}

const SECTION = 'border-t border-divider py-14 sm:py-20 lg:grid lg:grid-cols-[16rem_1fr] lg:gap-12'

export function LandingPage() {
  const repo = githubUrl(import.meta.env)
  return (
    <div className="min-h-screen">
      <title>DocIntel: ask your documents, check every answer</title>
      {/* Aligned with the page column below, unlike the app shell's full-width inset. */}
      <header className="mx-auto flex max-w-6xl items-center justify-between gap-3 px-4 py-4 sm:px-8">
        <Wordmark inset={false} />
        <nav aria-label="Account">
          <Actions where="header" />
        </nav>
      </header>

      <main className="mx-auto max-w-6xl px-4 sm:px-8">
        <section className="grid items-start gap-12 py-14 sm:py-20 lg:grid-cols-[minmax(0,1fr)_minmax(0,28rem)] lg:gap-16">
          <div className="max-w-xl">
            <h1 className="text-[2rem] leading-[1.15] font-semibold tracking-tight text-balance sm:text-[2.5rem]">
              Ask your documents. Check every answer.
            </h1>
            <p className="mt-5 text-base leading-[1.7] text-muted sm:text-lg">
              Upload PDF, Word or text files and ask questions in plain language. Every citation
              opens the exact passage it came from.
            </p>
            <div className="mt-8">
              <Actions where="hero" />
            </div>
          </div>
          <ExampleAnswer />
        </section>

        <section aria-labelledby="how-heading" className={SECTION}>
          <h2 id="how-heading" className="text-title font-semibold">
            How it works
          </h2>
          <ol className="mt-6 grid gap-8 sm:grid-cols-3 lg:mt-0">
            {STEPS.map(([title, text], i) => (
              <li key={title}>
                <span aria-hidden="true" className="data text-muted">
                  {i + 1}
                </span>
                <h3 className="mt-2 text-base font-semibold">{title}</h3>
                <p className="mt-1 leading-[1.7] text-muted">{text}</p>
              </li>
            ))}
          </ol>
        </section>

        <section aria-labelledby="checked-heading" className={SECTION}>
          <h2 id="checked-heading" className="text-title font-semibold">
            Built to be checked
          </h2>
          <ul className="mt-6 max-w-2xl space-y-4 text-base leading-[1.7] lg:mt-0">
            {CHECKS.map((text) => (
              <li key={text} className="border-l-2 border-control pl-4">
                {text}
              </li>
            ))}
          </ul>
        </section>

        <section aria-labelledby="know-heading" className={SECTION}>
          <h2 id="know-heading" className="text-title font-semibold">
            Good to know
          </h2>
          <div className="mt-6 max-w-2xl space-y-4 text-base leading-[1.7] lg:mt-0">
            <ul className="list-disc space-y-2 pl-6 marker:text-muted">
              <li>
                PDF, DOCX and TXT files up to <span className="data">{MAX_FILE_MB} MB</span>.
              </li>
              <li>
                PDFs up to <span className="data">{MAX_PDF_PAGES}</span> pages.
              </li>
              <li>No scanned documents: the text must be selectable.</li>
            </ul>
            <p className="text-muted">
              Passages relevant to your question are sent to Google&apos;s Gemini API to write the
              answer, so do not upload confidential files.
            </p>
          </div>
        </section>
      </main>

      <footer className="border-t border-divider">
        <div className="mx-auto flex max-w-6xl items-center justify-between gap-4 px-4 py-6 text-small text-muted sm:px-8">
          <span>DocIntel</span>
          {repo && (
            <a href={repo} className="text-info underline underline-offset-2">
              GitHub
            </a>
          )}
        </div>
      </footer>
    </div>
  )
}
