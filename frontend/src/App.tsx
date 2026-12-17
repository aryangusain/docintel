import { ChartColumn, FileText, FlaskConical, LogOut, MessageSquare } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes, useMatch } from 'react-router-dom'
import { AuthProvider } from './auth/AuthProvider'
import { useAuth, type AuthUser } from './auth/context'
import { LoginPage } from './auth/LoginPage'
import { SHELL_INSET, Wordmark } from './components/Wordmark'
import { ChatPage } from './chat/ChatPage'
import { ChatProvider } from './chat/ChatProvider'
import { DocumentsPage } from './documents/DocumentsPage'
import { LandingPage } from './landing/LandingPage'
import { PlaygroundPage } from './playground/PlaygroundPage'
import { supabase } from './lib/supabase'

// Lazy: recharts is loaded only when the Evaluation page is opened.
const EvaluationPage = lazy(() =>
  import('./evaluation/EvaluationPage').then((m) => ({ default: m.EvaluationPage })),
)

function Loading() {
  return (
    <p role="status" className="p-8 text-muted">
      Loading…
    </p>
  )
}

const navLink = ({ isActive }: { isActive: boolean }) =>
  `relative flex items-center gap-2 rounded-md font-medium max-md:size-9 max-md:justify-center md:px-2 md:py-1.5 ${
    isActive ? 'bg-raised text-text' : 'text-muted hover:bg-raised hover:text-text'
  }`

const NAV = [
  { to: '/documents', label: 'Documents', Icon: FileText },
  { to: '/chat', label: 'Chat', Icon: MessageSquare },
  { to: '/playground', label: 'Playground', Icon: FlaskConical },
  { to: '/evaluation', label: 'Evaluation', Icon: ChartColumn },
]

function ProtectedLayout({ user }: { user: AuthUser }) {
  const chat = useMatch('/chat') !== null
  const wide = useMatch('/playground') !== null // four result columns from xl
  return (
    <div className="relative flex h-dvh flex-col md:flex-row">
      <a
        href="#main"
        // Focus directly: no #main left in the URL, and it works when the hash is already #main.
        onClick={(e) => {
          e.preventDefault()
          document.getElementById('main')?.focus()
        }}
        className="btn btn-primary sr-only focus-visible:not-sr-only focus-visible:absolute focus-visible:top-2 focus-visible:left-2 focus-visible:z-20"
      >
        Skip to content
      </a>
      <header
        className={`flex items-center gap-3 border-b border-divider bg-surface ${SHELL_INSET} md:h-full md:w-50 md:shrink-0 md:flex-col md:items-stretch md:gap-5 md:border-r md:border-b-0`}
      >
        <Wordmark />
        <nav aria-label="Main" className="flex gap-1 md:flex-col">
          {NAV.map(({ to, label, Icon }) => (
            <NavLink key={to} to={to} className={navLink}>
              <Icon aria-hidden="true" className="size-4 shrink-0" />
              {/* Icons only in the small-screen top bar; the name stays the accessible name. */}
              <span className="max-md:sr-only">{label}</span>
            </NavLink>
          ))}
        </nav>
        <div className="ml-auto flex min-w-0 items-center gap-2 md:mt-auto md:ml-0 md:flex-col md:items-stretch md:border-t md:border-divider md:pt-3">
          <span
            className="hidden truncate text-small text-muted md:block md:px-2"
            title={user.email}
          >
            {user.email}
          </span>
          <button
            type="button"
            className={`${navLink({ isActive: false })} cursor-pointer`}
            onClick={() => void supabase.auth.signOut()}
          >
            <LogOut aria-hidden="true" className="size-4 shrink-0" />
            <span className="max-md:sr-only">Log out</span>
          </button>
        </div>
      </header>
      {/* Exactly 100dvh: the page area scrolls, never the document. Every scroll container is
          position: relative, so visually hidden (absolute) children stay inside it instead of
          extending the document. The chat page scrolls its own conversation. */}
      <main
        id="main"
        tabIndex={-1}
        className={
          chat
            ? 'relative min-h-0 min-w-0 flex-1 outline-none overflow-hidden'
            : 'relative min-h-0 min-w-0 flex-1 outline-none overflow-y-auto px-4 py-6 sm:px-8 md:py-8'
        }
      >
        <div className={chat ? 'h-full' : wide ? 'mx-auto max-w-[100rem]' : 'mx-auto max-w-5xl'}>
          <ChatProvider>
            <Outlet />
          </ChatProvider>
        </div>
      </main>
    </div>
  )
}

function RequireAuth() {
  const auth = useAuth()
  if (auth.status === 'loading') return <Loading />
  if (auth.status === 'signedOut') return <Navigate to="/login" replace />
  // Keyed on the user id only: token refreshes and repeated SIGNED_IN events keep the same
  // tree, while a different user gets fresh page state.
  return <ProtectedLayout key={auth.user.id} user={auth.user} />
}

function LoginRoute() {
  const auth = useAuth()
  if (auth.status === 'loading') return <Loading />
  if (auth.status === 'signedIn') return <Navigate to="/documents" replace />
  return <LoginPage />
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/" element={<LandingPage />} />
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<RequireAuth />}>
        <Route path="/documents" element={<DocumentsPage />} />
        <Route path="/chat" element={<ChatPage />} />
        <Route path="/playground" element={<PlaygroundPage />} />
        <Route
          path="/evaluation"
          element={
            <Suspense fallback={<Loading />}>
              <EvaluationPage />
            </Suspense>
          }
        />
      </Route>
      <Route path="*" element={<Navigate to="/documents" replace />} />
    </Routes>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </AuthProvider>
  )
}
