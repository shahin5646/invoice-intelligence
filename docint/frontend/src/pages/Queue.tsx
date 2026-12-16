import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { TaskTable } from '@/components/queue/TaskTable'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ApiError, api, type ReviewTaskSummary } from '@/lib/api'

type QueueFilter = 'open' | 'resolved' | 'all'

export function QueuePage() {
  const [filter, setFilter] = useState<QueueFilter>('open')
  const [reloadKey, setReloadKey] = useState(0)
  const [items, setItems] = useState<ReviewTaskSummary[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let active = true
    api
      .listReviewTasks(filter === 'all' ? undefined : { status: filter })
      .then((res) => {
        if (!active) return
        setItems(res.items)
        setError(null)
        setLoading(false)
      })
      .catch((err: unknown) => {
        if (!active) return
        setError(err instanceof ApiError ? err.detail : 'Failed to load review queue')
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [filter, reloadKey])

  function selectFilter(nextFilter: QueueFilter) {
    setLoading(true)
    setError(null)
    setFilter(nextFilter)
  }

  function retryLoad() {
    setLoading(true)
    setError(null)
    setReloadKey((k) => k + 1)
  }

  async function handleExport(kind: 'csv' | 'xlsx') {
    try {
      const blob =
        kind === 'csv' ? await api.downloadApprovedCsv() : await api.downloadApprovedXlsx()
      const url = URL.createObjectURL(blob)
      const anchor = document.createElement('a')
      anchor.href = url
      anchor.download = kind === 'csv' ? 'approved_invoices.csv' : 'approved_invoices.xlsx'
      anchor.click()
      URL.revokeObjectURL(url)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Export failed')
    }
  }

  const quarantinedCount = items.filter((item) => item.document_status === 'QUARANTINED').length

  return (
    <main className="mx-auto flex max-w-6xl flex-col gap-6 px-6 pt-8 pb-12">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex flex-col gap-1.5">
          <h1 className="m-0 text-2xl font-bold tracking-[-0.01em] text-[#0F172A]">Review queue</h1>
          <p className="m-0 text-[#475569]">
            Select a task to inspect evidence boxes and approve or reject.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex items-center gap-2" role="group" aria-label="Filter queue">
            {(['open', 'resolved', 'all'] as const).map((nextFilter) => (
              <Button
                key={nextFilter}
                type="button"
                size="sm"
                variant={filter === nextFilter ? 'default' : 'outline'}
                onClick={() => selectFilter(nextFilter)}
              >
                {nextFilter === 'open' ? 'Open' : nextFilter === 'resolved' ? 'Resolved' : 'All'}
              </Button>
            ))}
          </div>
          <Button type="button" size="sm" variant="outline" onClick={() => void handleExport('csv')}>
            Export CSV
          </Button>
          <Button type="button" size="sm" variant="outline" onClick={() => void handleExport('xlsx')}>
            Export Excel
          </Button>
        </div>
      </div>

      {loading && (
        <Card role="status" aria-live="polite" data-testid="queue-loading">
          <p className="text-sm text-slate-700">Loading review queue...</p>
        </Card>
      )}

      {!loading && error && (
        <Card role="alert" data-testid="queue-error" className="border-red-300 bg-red-50">
          <p className="text-sm font-medium text-red-900">Could not load review queue: {error}</p>
          <Button type="button" size="sm" variant="outline" className="mt-3" onClick={retryLoad}>
            Retry
          </Button>
        </Card>
      )}

      {!loading && !error && items.length === 0 && (
        <Card data-testid="queue-empty">
          <p className="text-sm font-medium text-slate-900">No review tasks in queue.</p>
          <p className="mt-1 text-sm text-slate-600">
            Upload a document to start extraction and validation.
          </p>
          <Link
            to="/upload"
            className="mt-3 inline-block text-sm font-medium text-slate-900 underline underline-offset-2"
          >
            Go to Upload
          </Link>
        </Card>
      )}

      {!loading && !error && quarantinedCount > 0 && (
        <Card
          role="region"
          aria-label="Quarantined documents"
          data-testid="queue-quarantined"
          className="border-red-300 bg-red-50"
        >
          <p className="text-sm font-semibold text-red-900">
            Quarantined items present ({quarantinedCount}) — inspect failure details before acting.
          </p>
        </Card>
      )}

      {!loading && !error && items.length > 0 && <TaskTable items={items} />}
    </main>
  )
}
