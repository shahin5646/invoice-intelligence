import { useEffect, useState, type ReactNode } from 'react'
import { BrowserRouter, Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router'
import { UploadProvider } from '@/context/UploadContext'
import { useOptionalUpload } from '@/context/useUpload'
import { api } from '@/lib/api'
import { clearToken, isAuthenticated } from '@/lib/auth'
import { AdminQueuesPage } from '@/pages/AdminQueues'
import { BatchReviewPage } from '@/pages/BatchReview'
import { ContractsPage } from '@/pages/Contracts'
import { LoginPage } from '@/pages/Login'
import { PasswordResetPage } from '@/pages/PasswordReset'
import { QueuePage } from '@/pages/Queue'
import { ReviewPage } from '@/pages/Review'
import { SignupPage } from '@/pages/Signup'
import { UploadPage } from '@/pages/Upload'

function UploadStatusPill() {
  const upload = useOptionalUpload()
  const location = useLocation()
  if (!upload || location.pathname === '/upload') return null
  const activeCount = upload.entries.filter(
    (e) =>
      e.status === 'HASHING' ||
      e.status === 'UPLOADING' ||
      e.status === 'QUEUED' ||
      e.status === 'PROCESSING',
  ).length
  if (activeCount === 0) return null
  return (
    <Link
      to="/upload"
      className="rounded-full bg-amber-100 px-2.5 py-1 text-xs font-medium text-amber-900 no-underline hover:bg-amber-200"
    >
      {activeCount} processing
    </Link>
  )
}

function RequireAuth({ children }: { children: ReactNode }) {
  if (!isAuthenticated()) {
    return <Navigate to="/login" replace />
  }
  return <>{children}</>
}

function Header() {
  const navigate = useNavigate()
  const authed = isAuthenticated()
  const [demoMode, setDemoMode] = useState(false)

  useEffect(() => {
    let active = true
    void api
      .getHealth()
      .then((h) => {
        if (active && h.demo_fake_model) setDemoMode(true)
      })
      .catch(() => {})
    return () => {
      active = false
    }
  }, [])

  return (
    <header className="border-b border-slate-200 bg-white">
      {demoMode && (
        <div
          role="status"
          className="bg-amber-100 px-6 py-1.5 text-center text-xs font-medium text-amber-900"
        >
          DEMO MODE (fake model — supports the 18 synthetic sample files only)
        </div>
      )}
      <nav
        aria-label="Main"
        className="mx-auto flex min-h-[56px] max-w-6xl flex-wrap items-center gap-8 px-6"
      >
        <Link to="/queue" className="text-base font-bold text-[#0F172A] no-underline">
          DocInt
        </Link>
        {authed && (
          <div className="flex gap-2 self-stretch">
            {(
              [
                ['/upload', 'Upload'],
                ['/queue', 'Review queue'],
                ['/contracts', 'Contracts'],
                ['/admin/queues', 'Queues'],
              ] as const
            ).map(([to, label]) => (
              <NavLink
                key={to}
                to={to}
                className={({ isActive }) =>
                  [
                    'flex min-h-[56px] items-center px-2 no-underline transition-colors',
                    isActive
                      ? 'font-semibold text-[#0F172A] shadow-[inset_0_-2px_0_#0F172A]'
                      : 'font-medium text-[#475569] hover:text-[#0F172A]',
                  ].join(' ')
                }
              >
                {label}
              </NavLink>
            ))}
          </div>
        )}
        <div className="ml-auto">
          {authed ? (
            <button
              type="button"
              className="btn min-h-[44px] cursor-pointer border-0 bg-white px-2 text-sm font-medium text-[#475569] hover:text-[#0F172A]"
              onClick={() => {
                void api.logout().catch(() => {})
                clearToken()
                navigate('/login', { replace: true })
              }}
            >
              Sign out
            </button>
          ) : (
            <Link to="/login" className="text-sm font-medium text-[#475569] no-underline hover:text-[#0F172A]">
              Login
            </Link>
          )}
          <UploadStatusPill />
        </div>
      </nav>
    </header>
  )
}

export function App() {
  return (
    <BrowserRouter>
      <UploadProvider>
        <Header />
        <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route path="/signup" element={<SignupPage />} />
        <Route path="/reset-password" element={<PasswordResetPage />} />
        <Route
          path="/contracts"
          element={
            <RequireAuth>
              <ContractsPage />
            </RequireAuth>
          }
        />
        <Route
          path="/upload"
          element={
            <RequireAuth>
              <UploadPage />
            </RequireAuth>
          }
        />
        <Route
          path="/queue"
          element={
            <RequireAuth>
              <QueuePage />
            </RequireAuth>
          }
        />
        <Route
          path="/review"
          element={
            <RequireAuth>
              <BatchReviewPage />
            </RequireAuth>
          }
        />
        <Route
          path="/review/:taskId"
          element={
            <RequireAuth>
              <ReviewPage />
            </RequireAuth>
          }
        />
        <Route
          path="/admin/queues"
          element={
            <RequireAuth>
              <AdminQueuesPage />
            </RequireAuth>
          }
        />
        <Route path="*" element={<Navigate to="/queue" replace />} />
        </Routes>
      </UploadProvider>
    </BrowserRouter>
  )
}

export default App
