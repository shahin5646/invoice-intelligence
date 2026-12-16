import { useState, type FormEvent } from 'react'
import { Link } from 'react-router'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ApiError, api } from '@/lib/api'

export function PasswordResetPage() {
  const [email, setEmail] = useState('')
  const [token, setToken] = useState('')
  const [newPassword, setNewPassword] = useState('')
  const [statusMsg, setStatusMsg] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function handleRequest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setStatusMsg(null)
    setBusy(true)
    try {
      const res = await api.requestPasswordReset(email.trim())
      setStatusMsg(
        res.reset_token
          ? `Reset token issued (dev): ${res.reset_token}`
          : 'If an account matches that email, a reset token has been issued.',
      )
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Request failed')
    } finally {
      setBusy(false)
    }
  }

  async function handleConfirm(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError(null)
    setStatusMsg(null)
    setBusy(true)
    try {
      await api.confirmPasswordReset(token.trim(), newPassword)
      setStatusMsg('Password updated. You may now sign in.')
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Reset failed')
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="mx-auto max-w-md space-y-6 px-4 py-12">
      <Card>
        <h1 className="text-lg font-semibold text-slate-900">Reset Password</h1>
        <form onSubmit={handleRequest} className="mt-4 space-y-3">
          <div>
            <label htmlFor="reset-email" className="block text-sm font-medium text-slate-700">
              Account Email
            </label>
            <Input
              id="reset-email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="mt-1"
            />
          </div>
          <Button type="submit" className="w-full" disabled={busy}>
            Request reset token
          </Button>
        </form>

        <form onSubmit={handleConfirm} className="mt-6 space-y-3 border-t border-slate-200 pt-5">
          <div>
            <label htmlFor="reset-token" className="block text-sm font-medium text-slate-700">
              Reset Token
            </label>
            <Input
              id="reset-token"
              required
              value={token}
              onChange={(e) => setToken(e.target.value)}
              className="mt-1"
            />
          </div>
          <div>
            <label htmlFor="new-password" className="block text-sm font-medium text-slate-700">
              New Password (min 8 characters)
            </label>
            <Input
              id="new-password"
              type="password"
              required
              minLength={8}
              value={newPassword}
              onChange={(e) => setNewPassword(e.target.value)}
              className="mt-1"
            />
          </div>
          <Button type="submit" variant="outline" className="w-full" disabled={busy}>
            Confirm new password
          </Button>
        </form>

        <div aria-live="polite" className="mt-4">
          {statusMsg && <p className="text-sm text-emerald-700">{statusMsg}</p>}
          {error && (
            <p role="alert" className="text-sm text-red-700">
              {error}
            </p>
          )}
        </div>
        <p className="mt-4 text-center text-sm text-slate-600">
          <Link to="/login" className="font-medium text-slate-900 underline">
            Back to Sign in
          </Link>
        </p>
      </Card>
    </main>
  )
}
