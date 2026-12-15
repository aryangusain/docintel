import { BrowserRouter, Navigate, NavLink, Outlet, Route, Routes } from 'react-router-dom'
import { AuthProvider } from './auth/AuthProvider'
import { useAuth, type AuthUser } from './auth/context'
import { LoginPage } from './auth/LoginPage'
import { ChatPage } from './chat/ChatPage'
import { DocumentsPage } from './documents/DocumentsPage'
import { supabase } from './lib/supabase'

function Loading() {
  return (
    <p role="status" className="p-8 text-muted">
      Loading…
    </p>
  )
}

const navLink = ({ isActive }: { isActive: boolean }) =>
  `rounded-md px-3 py-1.5 font-medium ${isActive ? 'bg-accent-soft text-accent' : 'text-muted hover:text-ink'}`

function ProtectedLayout({ user }: { user: AuthUser }) {
  return (
    <div className="min-h-screen">
      <header className="border-b border-line bg-paper">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-6 gap-y-2 px-6 py-3">
          <span className="font-semibold">DocIntel</span>
          <nav aria-label="Main" className="flex gap-1">
            <NavLink to="/documents" className={navLink}>
              Documents
            </NavLink>
            <NavLink to="/chat" className={navLink}>
              Chat
            </NavLink>
          </nav>
          <div className="ml-auto flex items-center gap-3">
            <span className="text-small text-muted break-all">{user.email}</span>
            <button type="button" className="btn" onClick={() => void supabase.auth.signOut()}>
              Log out
            </button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">
        <Outlet />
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
      <Route path="/login" element={<LoginRoute />} />
      <Route element={<RequireAuth />}>
        <Route path="/documents" element={<DocumentsPage />} />
        <Route path="/chat" element={<ChatPage />} />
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
