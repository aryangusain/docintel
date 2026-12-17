import {
  ChartColumn,
  FlaskConical,
  MessageSquare,
  Quote,
  ShieldCheck,
  TextSearch,
  Upload,
  type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/context'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { Wordmark } from '../components/Wordmark'
import { MAX_FILE_MB } from '../documents/DocumentsPage'
import { githubUrl } from '../lib/env'

const MAX_PDF_PAGES = 50 // mirrors the backend default (MAX_PDF_PAGES)

const STEPS: [LucideIcon, string, string][] = [
  [
    Upload,
    'Upload a file',
    'Add a PDF, Word or text file to your library and it is indexed for search.',
  ],
  [
    MessageSquare,
    'Ask a question',
    'Type a question in plain language and the answer appears as it is written.',
  ],
  [
    TextSearch,
    'Open the source and check it',
    'Click a citation to read the full passage the answer is based on.',
  ],
]

// Only what exists today. No evaluation numbers: the results are not official yet.
const FEATURES: [LucideIcon, string, string][] = [
  [
    Quote,
    'Citations you can check',
    'Citations are built from the retrieved passages, not written by the model, and each one opens its source. If nothing relevant is found, the model is told to say so instead of guessing.',
  ],
  [
    FlaskConical,
    'Retrieval playground',
    'Run a question through semantic, keyword, hybrid and reranked search and see how each stage ranks the passages, without generating an answer.',
  ],
  [
    ChartColumn,
    'Evaluation dashboard',
    'Saved evaluation runs on a fixed question set: retrieval ablations, refusals, answer quality and latency, with the limits of each run stated.',
  ],
  [
    ShieldCheck,
    'Security',
    'Each account sees only its own documents, filtered in the database query. Text inside your files is treated as data, never as instructions.',
  ],
]

/**
 * Sign-in dependent actions. While the session loads, an empty slot of the same height keeps
 * the layout still and never shows the wrong buttons.
 */
function Actions({ where }: { where: 'header' | 'hero' }) {
  const auth = useAuth()
  if (auth.status === 'loading') return <div aria-hidden="true" className="h-9" />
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

const INNER = 'mx-auto max-w-6xl px-4 sm:px-8'

/**
 * A landing section. The background (if any) runs edge to edge; the content stays in the page
 * column. Split: from lg, the heading takes the left third and the content the rest.
 */
function Band({
  id,
  title,
  className = '',
  split = false,
  divided = false,
  children,
}: {
  id: string
  title: string
  className?: string
  split?: boolean
  /** A divider above the section, inside the content width */
  divided?: boolean
  children: ReactNode
}) {
  return (
    <section aria-labelledby={`${id}-heading`} className={className}>
      <div className={INNER}>
        <div
          className={`py-12 lg:py-18 ${divided ? 'border-t border-divider' : ''} ${
            split ? 'lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(0,2fr)] lg:gap-12' : ''
          }`}
        >
          <h2 id={`${id}-heading`} className="text-heading">
            {title}
          </h2>
          <div className={split ? 'mt-8 lg:mt-0' : 'mt-8'}>{children}</div>
        </div>
      </div>
    </section>
  )
}

function IconItem({ Icon, title, text }: { Icon: LucideIcon; title: string; text: string }) {
  return (
    <>
      <Icon aria-hidden="true" className="size-5 text-accent" />
      <h3 className="mt-3 text-reading font-semibold">{title}</h3>
      <p className="mt-1 max-w-[52ch] text-reading text-muted">{text}</p>
    </>
  )
}

export function LandingPage() {
  const repo = githubUrl(import.meta.env)
  return (
    <div className="min-h-screen">
      <title>DocIntel: ask your documents, check every answer</title>
      <header className={`${INNER} flex items-center justify-between gap-3 py-4`}>
        <Wordmark inset={false} size="lg" />
        <nav aria-label="Account">
          <Actions where="header" />
        </nav>
      </header>

      <main>
        <section
          className={`${INNER} grid items-center gap-10 pt-8 pb-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,36rem)] lg:gap-16 lg:pt-6 lg:pb-18`}
        >
          <div className="max-w-xl">
            {/* Exactly two lines from xl; it wraps naturally on narrower screens. */}
            <h1 className="text-display-sm text-balance sm:text-display">
              <span className="xl:block xl:whitespace-nowrap">Ask your documents.</span>{' '}
              <span className="xl:block xl:whitespace-nowrap">Check every answer.</span>
            </h1>
            <p className="mt-5 text-reading text-muted sm:text-lg sm:leading-[1.7]">
              Upload PDF, Word or text files and ask questions in plain language. Every citation
              opens the exact passage it came from.
            </p>
            <div className="mt-8">
              <Actions where="hero" />
            </div>
          </div>
          <ExampleAnswer />
        </section>

        <Band id="how" title="How it works" className="border-y border-divider bg-surface">
          <ol className="grid gap-10 sm:grid-cols-3">
            {STEPS.map(([Icon, title, text]) => (
              <li key={title}>
                <IconItem Icon={Icon} title={title} text={text} />
              </li>
            ))}
          </ol>
        </Band>

        <Band id="features" title="Built to be checked" split>
          <ul className="grid gap-x-12 gap-y-10 md:grid-cols-2">
            {FEATURES.map(([Icon, title, text]) => (
              <li key={title}>
                <IconItem Icon={Icon} title={title} text={text} />
              </li>
            ))}
          </ul>
        </Band>

        <Band id="know" title="Good to know" split divided>
          <div className="max-w-2xl space-y-4 text-reading">
            <ul className="list-disc space-y-2 pl-6 marker:text-muted">
              <li>PDF, DOCX and TXT files up to {MAX_FILE_MB} MB.</li>
              <li>PDFs up to {MAX_PDF_PAGES} pages.</li>
              <li>No scanned documents: the text must be selectable.</li>
            </ul>
            <p className="text-muted">
              Passages relevant to your question are sent to Google&apos;s Gemini API to write the
              answer, so do not upload confidential files.
            </p>
          </div>
        </Band>
      </main>

      <footer>
        <div
          className={`${INNER} flex items-center justify-between gap-4 py-8 text-small text-muted`}
        >
          <Wordmark inset={false} />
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
