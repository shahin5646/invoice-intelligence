import { useCallback, useEffect, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  api,
  ApiError,
  type DeadLetterJobItem,
  type EgressBlockedResponse,
  type QueueDashboardResponse,
} from '@/lib/api'

export function AdminQueuesPage() {
  const [dashboard, setDashboard] = useState<QueueDashboardResponse | null>(null)
  const [deadLetters, setDeadLetters] = useState<DeadLetterJobItem[]>([])
  const [egressBlocked, setEgressBlocked] = useState<EgressBlockedResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [busyDocId, setBusyDocId] = useState<string | null>(null)

  const loadDashboard = useCallback(async () => {
    const [dash, dlq, egress] = await Promise.all([
      api.getQueueDashboard(),
      api.listDeadLetter(),
      api.getEgressBlocked(),
    ])
    setDashboard(dash)
    setDeadLetters(dlq)
    setEgressBlocked(egress)
  }, [])

  const refresh = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      await loadDashboard()
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        setError('Admin role required to view queue and failure dashboards.')
      } else {
        setError(err instanceof Error ? err.message : 'Failed to load queue dashboard')
      }
    } finally {
      setLoading(false)
    }
  }, [loadDashboard])

  useEffect(() => {
    let active = true
    void (async () => {
      try {
        const [dash, dlq, egress] = await Promise.all([
          api.getQueueDashboard(),
          api.listDeadLetter(),
          api.getEgressBlocked(),
        ])
        if (!active) return
        setDashboard(dash)
        setDeadLetters(dlq)
        setEgressBlocked(egress)
      } catch (err) {
        if (!active) return
        if (err instanceof ApiError && err.status === 403) {
          setError('Admin role required to view queue and failure dashboards.')
        } else {
          setError(err instanceof Error ? err.message : 'Failed to load queue dashboard')
        }
      } finally {
        if (active) setLoading(false)
      }
    })()
    return () => {
      active = false
    }
  }, [])

  async function handleAction(docId: string, action: 'retry' | 'reprocess' | 'release-egress') {
    setBusyDocId(docId)
    setError(null)
    try {
      if (action === 'retry') {
        await api.retryDocument(docId)
      } else if (action === 'reprocess') {
        await api.reprocessDocument(docId)
      } else {
        await api.releaseEgressDocument(docId)
      }
      await refresh()
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${action} document`)
    } finally {
      setBusyDocId(null)
    }
  }

  return (
    <main className="mx-auto flex max-w-6xl flex-col gap-6 px-6 pt-8 pb-12">
      <div className="flex items-center justify-between">
        <div className="flex flex-col gap-1.5">
          <h1 className="m-0 text-2xl font-bold tracking-[-0.01em] text-[#0F172A]">Queue &amp; Failure Dashboard</h1>
          <p className="m-0 text-[#475569]">
            Monitor job queues, failure reasons, and re-queue dead-lettered documents.
          </p>
        </div>
        <Button type="button" variant="outline" size="sm" onClick={() => void refresh()}>
          Refresh
        </Button>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      {loading && !dashboard && (
        <p className="text-sm text-slate-500">Loading queue metrics...</p>
      )}

      {dashboard && (
        <section className="grid gap-4 sm:grid-cols-4">
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium uppercase text-slate-500">Queued Jobs</div>
            <div className="mt-1 text-2xl font-semibold text-slate-900">
              {dashboard.jobs_by_status.queued ?? 0}
            </div>
            <div className="mt-1 text-xs text-slate-500">
              Oldest age:{' '}
              {dashboard.oldest_queued_age_seconds !== null
                ? `${Math.round(dashboard.oldest_queued_age_seconds)}s`
                : '—'}
            </div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium uppercase text-slate-500">Running Jobs</div>
            <div className="mt-1 text-2xl font-semibold text-slate-900">
              {dashboard.jobs_by_status.running ?? 0}
            </div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium uppercase text-slate-500">Completed Jobs</div>
            <div className="mt-1 text-2xl font-semibold text-slate-900">
              {dashboard.jobs_by_status.done ?? 0}
            </div>
          </div>
          <div className="rounded-lg border border-slate-200 bg-white p-4">
            <div className="text-xs font-medium uppercase text-slate-500">Dead-Letter Jobs</div>
            <div className="mt-1 text-2xl font-semibold text-red-600">
              {dashboard.dead_letter_count}
            </div>
          </div>
        </section>
      )}

      {dashboard && dashboard.failure_reasons.length > 0 && (
        <section className="rounded-lg border border-slate-200 bg-white p-4">
          <h2 className="text-sm font-semibold text-slate-900">Failure Reasons</h2>
          <ul className="mt-2 space-y-1 text-sm text-slate-700">
            {dashboard.failure_reasons.map((r) => (
              <li key={r.error} className="flex justify-between">
                <span className="font-mono">{r.error}</span>
                <span className="font-medium">{r.count}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-4 py-3">
          <h2 className="text-sm font-semibold text-slate-900">Dead-Letter Queue</h2>
        </div>
        {deadLetters.length === 0 ? (
          <p className="p-4 text-sm text-slate-500">No dead-letter jobs.</p>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-2">Document</th>
                <th className="px-4 py-2">Run</th>
                <th className="px-4 py-2">Attempts</th>
                <th className="px-4 py-2">Error</th>
                <th className="px-4 py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {deadLetters.map((item) => (
                <tr key={item.job_id}>
                  <td className="px-4 py-2 font-mono text-xs">{item.document_id}</td>
                  <td className="px-4 py-2">
                    {item.run_no}{' '}
                    <span className="ml-1 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">
                      {item.kind === 'resume' ? 'Finalize failed' : 'Process failed'}
                    </span>
                  </td>
                  <td className="px-4 py-2">
                    {item.attempts}/{item.max_attempts}
                  </td>
                  <td className="px-4 py-2 font-mono text-xs text-red-700">
                    {item.last_error ?? item.failure_reason ?? 'unknown'}
                  </td>
                  <td className="px-4 py-2 text-right space-x-2">
                    <Button
                      type="button"
                      size="sm"
                      disabled={busyDocId === item.document_id}
                      onClick={() => void handleAction(item.document_id, 'retry')}
                    >
                      Retry
                    </Button>
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      disabled={busyDocId === item.document_id}
                      onClick={() => void handleAction(item.document_id, 'reprocess')}
                    >
                      Reprocess
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section className="rounded-lg border border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-4 py-3">
          <h2 className="text-sm font-semibold text-slate-900">Egress-Blocked Documents</h2>
        </div>
        {egressBlocked && egressBlocked.items.length > 0 && !egressBlocked.release_allowed && (
          <div
            role="status"
            className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-xs text-amber-950"
          >
            Release disabled: remote endpoint <code>{egressBlocked.endpoint_host}</code> is not
            approved in config. Set <code>ALLOW_REMOTE_LLM_ON_REAL_DATA=true</code> or add{' '}
            <code>{egressBlocked.endpoint_host}</code> to <code>LLM_ALLOWED_HOSTS</code>, then
            refresh.
          </div>
        )}
        {!egressBlocked || egressBlocked.items.length === 0 ? (
          <p className="p-4 text-sm text-slate-600">No egress-blocked documents.</p>
        ) : (
          <table className="min-w-full divide-y divide-slate-200 text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase text-slate-600">
              <tr>
                <th className="px-4 py-2">Document</th>
                <th className="px-4 py-2">Run</th>
                <th className="px-4 py-2">Reason</th>
                <th className="px-4 py-2 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {egressBlocked.items.map((item) => (
                <tr key={item.document_id}>
                  <td className="px-4 py-2 font-mono text-xs">{item.document_id}</td>
                  <td className="px-4 py-2">{item.current_run}</td>
                  <td className="px-4 py-2 text-xs text-amber-900">
                    {item.failure_reason ?? 'remote model not approved for real data (Q4)'}
                  </td>
                  <td className="px-4 py-2 text-right">
                    {egressBlocked.release_allowed ? (
                      <Button
                        type="button"
                        size="sm"
                        disabled={busyDocId === item.document_id}
                        onClick={() => void handleAction(item.document_id, 'release-egress')}
                      >
                        Release
                      </Button>
                    ) : (
                      <span className="text-xs text-slate-500">Config approval required</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
    </main>
  )
}
