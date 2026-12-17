import {
  FileText,
  MessageSquare,
  MessageSquareText,
  ShieldCheck,
  TextSearch,
  Timer,
  Upload,
  type LucideIcon,
} from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/context'
import { ExampleAnswer } from '../components/ExampleAnswer'
import { Wordmark } from '../components/Wordmark'
import { MAX_FILE_MB, MAX_PDF_PAGES } from '../documents/DocumentsPage'
import { githubUrl } from '../lib/env'
import { RankingExample, RefusalExample } from './Previews'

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

// Only metrics the Evaluation page shows, and no results: those come from saved runs.
const MEASURES: [LucideIcon, string, string[]][] = [
  [
    TextSearch,
    'Retrieval',
    [
      'Recall@1, @3 and @5',
      'Precision@1, @3 and @5',
      'MRR',
      'For each pipeline stage added, from semantic search alone to the full pipeline, and by question category.',
    ],
  ],
  [
    MessageSquareText,
    'Answers',
    [
      'Correct, partial and incorrect answers',
      'Correct, wrong and missed refusals',
      'Faithfulness: claims supported by the cited passages',
      'Citation accuracy',
    ],
  ],
  [
    Timer,
    'Latency',
    [
      'P50 and P95 for each stage, from embedding to the full answer',
      'End to end, excluding auth, quota and network',
      'Indexing throughput: documents, pages and chunks per second',
    ],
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
 * A landing section: heading, optional one-line intro, content. The background (if any) runs
 * edge to edge; the content stays in the page column.
 */
function Band({
  id,
  title,
  intro,
  className = '',
  divided = false,
  children,
}: {
  id: string
  title: string
  intro?: string
  className?: string
  /** A divider above the section, inside the content width */
  divided?: boolean
  children: ReactNode
}) {
  return (
    <section aria-labelledby={`${id}-heading`} className={className}>
      <div className={INNER}>
        <div className={`py-12 lg:py-18 ${divided ? 'border-t border-divider' : ''}`}>
          <h2 id={`${id}-heading`} className="text-heading">
            {title}
          </h2>
          {intro && <p className="mt-3 max-w-[60ch] text-reading text-muted">{intro}</p>}
          <div className="mt-8">{children}</div>
        </div>
      </div>
    </section>
  )
}

function Step({
  n,
  Icon,
  title,
  text,
}: {
  n: number
  Icon: LucideIcon
  title: string
  text: string
}) {
  return (
    <>
      <div className="flex items-center gap-3">
        {/* The list is ordered; the visible number repeats that for sighted readers only. */}
        <span
          aria-hidden="true"
          className="data flex size-7 items-center justify-center rounded-md border border-control text-small"
        >
          {n}
        </span>
        <Icon aria-hidden="true" className="size-5 text-accent" />
      </div>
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
          className={`${INNER} grid items-center min-h-screen gap-10 pt-8 pb-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,36rem)] lg:gap-16 lg:pt-6 lg:pb-18`}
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
            {STEPS.map(([Icon, title, text], i) => (
              <li key={title}>
                <Step n={i + 1} Icon={Icon} title={title} text={text} />
              </li>
            ))}
          </ol>
        </Band>

        <section aria-labelledby="refusal-heading">
          <div
            className={`${INNER} grid items-center gap-8 py-12 lg:grid-cols-[minmax(0,1fr)_minmax(0,36rem)] lg:gap-16 lg:py-18`}
          >
            <div>
              <h2 id="refusal-heading" className="text-heading">
                When the answer isn&apos;t there
              </h2>
              <p className="mt-3 max-w-[48ch] text-reading text-muted">
                DocIntel is designed to say so instead of guessing.
              </p>
            </div>
            <RefusalExample />
          </div>
        </section>

        <Band
          id="ranking"
          title="See how each stage ranks passages"
          intro="The Playground runs one question through semantic, keyword, hybrid and reranked search, without generating an answer."
          className="border-y border-divider bg-surface"
        >
          <RankingExample />
        </Band>

        <Band
          id="measures"
          title="What the evaluation measures"
          intro="Saved runs on a fixed question set. Runs made outside the official environment are labelled “Local, not official”."
        >
          <div className="grid gap-10 md:grid-cols-3">
            {MEASURES.map(([Icon, title, items]) => (
              <div key={title}>
                <h3 className="flex items-center gap-2 text-reading font-semibold">
                  <Icon aria-hidden="true" className="size-5 text-accent" />
                  {title}
                </h3>
                <ul className="mt-3 space-y-2 text-reading text-muted">
                  {items.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </Band>

        <Band id="know" title="Good to know" divided>
          <div className="grid gap-10 md:grid-cols-2">
            <div>
              <h3 className="flex items-center gap-2 text-reading font-semibold">
                <ShieldCheck aria-hidden="true" className="size-5 text-accent" />
                Privacy
              </h3>
              <ul className="mt-3 space-y-2 text-reading text-muted">
                <li>Each account sees only its own documents, filtered in the database query.</li>
                <li>Text inside your files is treated as data, not as instructions.</li>
                <li>
                  Passages relevant to your question are sent to Google&apos;s Gemini API to write
                  the answer, so do not upload confidential files.
                </li>
              </ul>
            </div>
            <div>
              <h3 className="flex items-center gap-2 text-reading font-semibold">
                <FileText aria-hidden="true" className="size-5 text-accent" />
                Files
              </h3>
              <ul className="mt-3 space-y-2 text-reading text-muted">
                <li>PDF, DOCX and TXT files up to {MAX_FILE_MB} MB.</li>
                <li>PDFs up to {MAX_PDF_PAGES} pages.</li>
                <li>No scanned documents: the text must be selectable.</li>
              </ul>
            </div>
          </div>
        </Band>

        <section aria-labelledby="start-heading">
          <div className={INNER}>
            <div className="flex flex-col items-center border-t border-divider py-12 text-center lg:py-18">
              <h2 id="start-heading" className="text-heading">
                Try it on your own files
              </h2>
              <p className="mt-3 max-w-[48ch] text-reading text-muted">
                Upload a document, ask a question and open every source.
              </p>
              <div className="mt-8">
                <Actions where="header" />
              </div>
            </div>
          </div>
        </section>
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
