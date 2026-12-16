import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router'
import { StatusBadge } from '@/components/queue/StatusBadge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import {
  ApiError,
  api,
  type BatchItem,
  type BatchResponse,
  type RejectReasonCode,
} from '@/lib/api'
import { canReview } from '@/lib/auth'

type FilterKey = 'all' | 'needs_attention' | 'clean' | 'duplicates' | 'failed_blocked'

const REJECT_REASONS: Array<{ value: RejectReasonCode; label: string }> = [
  { value: 'not_an_invoice', label: 'Not an invoice' },
  { value: 'duplicate', label: 'Duplicate' },
  { value: 'unreadable', label: 'Unreadable' },
  { value: 'wrong_company', label: 'Wrong company' },
  { value: 'other', label: 'Other' },
]

const INITIAL_POLL_MS = 2000
const MAX_POLL_MS = 10000
const POLL_TIMEOUT_MS = 180000

function sumDecimalsByCurrency(items: BatchItem[]): Array<{ currency: string; total: string }> {
  const byCur = new Map<string, { cents: bigint; scale: number }>()
  for (const item of items) {
    if (!item.total) continue
    const cur = item.currency || 'UNKNOWN'
    const raw = item.total.trim()
    const match = /^(-?\d+)(?:\.(\d+))?$/.exec(raw)
    if (!match) continue
    const sign = raw.startsWith('-') ? -1n : 1n
    const whole = match[1].replace('-', '')
    const frac = (match[2] ?? '').slice(0, 2).padEnd(2, '0')
    const cents = sign * (BigInt(whole) * 100n + BigInt(frac))
    const prev = byCur.get(cur) ?? { cents: 0n, scale: 2 }
    byCur.set(cur, { cents: prev.cents + cents, scale: 2 })
  }
  return Array.from(byCur.entries()).map(([currency, { cents }]) => {
    const abs = cents < 0n ? -cents : cents
    const whole = abs / 100n
    const frac = (abs % 100n).toString().padStart(2, '0')
    return { currency, total: `${cents < 0n ? '-' : ''}${whole}.${frac}` }
  })
}

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

function InlinePasswordUnlock({
  documentId,
  onUnlocked,
}: {
  documentId: string
  onUnlocked: () => Promise<void>
}) {
  const [password, setPassword] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!password || busy) return
    const secret = password
    setPassword('')
    setErr(null)
    setBusy(true)
    try {
      await api.unlockDocumentPdf(documentId, secret)
      await onUnlocked()
    } catch (error) {
      setErr(error instanceof ApiError ? error.detail : 'Failed to unlock PDF')
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="mt-1 flex flex-wrap items-center gap-2">
      <input
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        placeholder="PDF password"
        aria-label="PDF password"
        autoComplete="off"
        className="min-h-[32px] rounded border border-slate-300 bg-white px-2 text-xs text-slate-900"
      />
      <Button type="submit" size="sm" variant="outline" disabled={busy || !password}>
        Unlock
      </Button>
      {err && (
        <span role="alert" className="text-xs text-red-700">
          {err}
        </span>
      )}
    </form>
  )
}

export function BatchReviewPage() {
  const [searchParams] = useSearchParams()
  const navigate = useNavigate()
  const batchId = searchParams.get('batch') ?? ''
  const allowReview = canReview()

  const [batch, setBatch] = useState<BatchResponse | null>(null)
  const [bulkApproveEnabled, setBulkApproveEnabled] = useState(false)
  const [filter, setFilter] = useState<FilterKey>('all')
  const [selectedIds, setSelectedIds] = useState<string[]>([])
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({})
  const [activeIndex, setActiveIndex] = useState(0)
  const [loading, setLoading] = useState(Boolean(batchId))
  const [error, setError] = useState<string | null>(null)
  const [announcement, setAnnouncement] = useState<string>('')
  const [pollTimedOut, setPollTimedOut] = useState(false)
  const [busy, setBusy] = useState(false)
  const [showApproveConfirm, setShowApproveConfirm] = useState(false)
  const [rejectModalTasks, setRejectModalTasks] = useState<string[] | null>(null)
  const [rejectReason, setRejectReason] = useState<RejectReasonCode>('not_an_invoice')
  const [bulkErrors, setBulkErrors] = useState<string[]>([])

  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const mountedRef = useRef(true)

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current)
      pollTimerRef.current = null
    }
  }, [])

  const fetchBatch = useCallback(async () => {
    if (!batchId) return null
    const data = await api.getBatch(batchId)
    if (mountedRef.current) {
      setBatch(data)
      setError(null)
    }
    return data
  }, [batchId])

  useEffect(() => {
    mountedRef.current = true
    if (!batchId) {
      return
    }

    let cancelled = false
    const startedAt = Date.now()

    const scheduleNext = (delayMs: number) => {
      clearPollTimer()
      if (!mountedRef.current || cancelled) return
      pollTimerRef.current = setTimeout(() => {
        pollTimerRef.current = null
        void runPoll(delayMs)
      }, delayMs)
    }

    const runPoll = async (currentDelayMs: number) => {
      if (!mountedRef.current || cancelled) return
      if (Date.now() - startedAt >= POLL_TIMEOUT_MS) {
        setPollTimedOut(true)
        return
      }
      try {
        const data = await fetchBatch()
        if (!mountedRef.current || cancelled || !data) return
        const hasPending = data.items.some(
          (i) => i.status === 'QUEUED' || i.status === 'PROCESSING' || i.status === 'AWAITING_UPLOAD',
        )
        if (hasPending || (data.finalizing_count ?? 0) > 0) {
          const elapsed = Date.now() - startedAt
          if (elapsed >= POLL_TIMEOUT_MS) {
            setPollTimedOut(true)
            return
          }
          const nextDelay = Math.min(currentDelayMs * 2, MAX_POLL_MS)
          scheduleNext(Math.min(nextDelay, POLL_TIMEOUT_MS - elapsed))
        }
      } catch (err) {
        if (!mountedRef.current || cancelled) return
        setError(err instanceof ApiError ? err.detail : 'Failed to load batch')
      } finally {
        if (mountedRef.current && !cancelled) {
          setLoading(false)
        }
      }
    }

    void api
      .getHealth()
      .then((h) => {
        if (mountedRef.current && !cancelled) {
          setBulkApproveEnabled(Boolean(h.bulk_approve_enabled))
        }
      })
      .catch(() => {})

    void runPoll(INITIAL_POLL_MS / 2)

    return () => {
      cancelled = true
      mountedRef.current = false
      clearPollTimer()
    }
  }, [batchId, clearPollTimer, fetchBatch])

  const filteredItems = useMemo(() => {
    if (!batch) return []
    return batch.items.filter((item) => {
      if (filter === 'all') return true
      if (filter === 'needs_attention') return item.status === 'NEEDS_REVIEW' && !item.is_clean
      if (filter === 'clean') return item.status === 'NEEDS_REVIEW' && item.is_clean
      if (filter === 'duplicates') return item.is_duplicate
      if (filter === 'failed_blocked') {
        return (
          item.status === 'QUARANTINED' ||
          item.status === 'EGRESS_BLOCKED' ||
          item.status === 'PASSWORD_REQUIRED'
        )
      }
      return true
    })
  }, [batch, filter])

  const selectedItems = useMemo(
    () => (batch?.items ?? []).filter((i) => i.review_task_id && selectedIds.includes(i.review_task_id)),
    [batch, selectedIds],
  )
  const currencyTotals = useMemo(() => sumDecimalsByCurrency(selectedItems), [selectedItems])

  const handleBulkSubmit = useCallback(
    async (taskIds: string[], decision: 'approve' | 'reject', reasonCode?: RejectReasonCode) => {
      if (taskIds.length === 0) return
      setBusy(true)
      setBulkErrors([])
      try {
        const res = await api.bulkDecision({
          task_ids: taskIds,
          decision,
          reason_code: decision === 'reject' ? reasonCode : undefined,
        })
        const failures = res.results.filter((r) => !r.ok).map((r) => `${r.task_id}: ${r.error}`)
        setBulkErrors(failures)
        setSelectedIds([])
        setShowApproveConfirm(false)
        setRejectModalTasks(null)
        setAnnouncement(
          `${res.succeeded} ${decision === 'approve' ? 'approved' : 'rejected'}${
            res.failed > 0 ? `, ${res.failed} refused` : ''
          }.`,
        )
        await fetchBatch()
      } catch (err) {
        setError(err instanceof ApiError ? err.detail : 'Bulk decision failed')
      } finally {
        setBusy(false)
      }
    },
    [fetchBatch],
  )

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null
      const tag = target?.tagName
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target?.isContentEditable) {
        return
      }
      if (filteredItems.length === 0 || showApproveConfirm || rejectModalTasks) return
      const key = e.key.toLowerCase()
      if (key === 'j') {
        e.preventDefault()
        setActiveIndex((idx) => {
          const next = Math.min(filteredItems.length - 1, idx + 1)
          setAnnouncement(`Selected row ${next + 1}: ${filteredItems[next]?.filename ?? ''}`)
          return next
        })
      } else if (key === 'k') {
        e.preventDefault()
        setActiveIndex((idx) => {
          const prev = Math.max(0, idx - 1)
          setAnnouncement(`Selected row ${prev + 1}: ${filteredItems[prev]?.filename ?? ''}`)
          return prev
        })
      } else if (key === 'enter') {
        const current = filteredItems[activeIndex]
        if (current?.review_task_id) {
          e.preventDefault()
          navigate(`/review/${current.review_task_id}?batch=${batchId}`)
        }
      } else if (key === 'a' && allowReview) {
        const current = filteredItems[activeIndex]
        if (current?.is_clean && current.review_task_id) {
          e.preventDefault()
          void handleBulkSubmit([current.review_task_id], 'approve')
        }
      } else if (key === 'r' && allowReview) {
        const current = filteredItems[activeIndex]
        if (current?.status === 'NEEDS_REVIEW' && current.review_task_id && !current.review_task_claimed_by_other) {
          e.preventDefault()
          setRejectModalTasks([current.review_task_id])
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [
    activeIndex,
    allowReview,
    batchId,
    filteredItems,
    handleBulkSubmit,
    navigate,
    rejectModalTasks,
    showApproveConfirm,
  ])

  function handleSelectAllClean() {
    if (!batch) return
    const cleanIds = batch.items
      .filter((i) => i.is_clean && i.review_task_id && !i.review_task_claimed_by_other)
      .map((i) => i.review_task_id!)
    setSelectedIds(cleanIds)
    setAnnouncement(`Selected ${cleanIds.length} clean documents.`)
  }

  async function handleExport(format: 'csv' | 'xlsx') {
    if (!batchId) return
    try {
      const blob =
        format === 'csv'
          ? await api.downloadApprovedCsv(batchId)
          : await api.downloadApprovedXlsx(batchId)
      triggerBlobDownload(blob, `batch_${batchId}_approved.${format}`)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Export failed')
    }
  }

  if (!batchId) {
    return (
      <main className="mx-auto max-w-6xl p-6">
        <Card role="alert">
          Missing batch ID. <Link to="/upload">Return to Upload</Link>.
        </Card>
      </main>
    )
  }

  return (
    <main className="mx-auto flex max-w-6xl flex-col gap-5 px-6 pt-8 pb-12">
      <div className="sr-only" aria-live="polite" role="status">
        {announcement}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="m-0 text-2xl font-bold text-[#0F172A]">Batch Review</h1>
          <p className="m-0 text-sm text-[#475569]">
            Batch <code className="text-xs">{batchId}</code>
            {batch ? ` · ${batch.counts.reviewed} of ${batch.counts.all} reviewed` : ''}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {(batch?.finalizing_count ?? 0) > 0 && (
            <span className="text-xs font-medium text-amber-800">
              {batch?.finalizing_count} {batch?.finalizing_count === 1 ? 'document' : 'documents'} finalizing
            </span>
          )}
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={(batch?.finalizing_count ?? 0) > 0}
            onClick={() => void handleExport('csv')}
          >
            Export approved from this batch (CSV)
          </Button>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={(batch?.finalizing_count ?? 0) > 0}
            onClick={() => void handleExport('xlsx')}
          >
            Export approved from this batch (XLSX)
          </Button>
          <Button type="button" variant="outline" size="sm" onClick={() => navigate('/upload')}>
            Back to Upload
          </Button>
        </div>
      </div>

      {pollTimedOut && (
        <Card role="status" className="border-amber-300 bg-amber-50 text-sm text-amber-950">
          Still processing; check the Review queue
        </Card>
      )}

      {(batch?.finalize_failed_count ?? 0) > 0 && (
        <Card role="alert" className="border-red-300 bg-red-50 text-sm text-red-900">
          {batch?.finalize_failed_count} failed to finalize, see{' '}
          <a href="/admin/queues" className="font-semibold underline">
            Queues
          </a>
        </Card>
      )}

      {error && (
        <Card role="alert" className="border-red-300 bg-red-50 text-sm text-red-900">
          {error}
        </Card>
      )}

      {bulkErrors.length > 0 && (
        <Card role="alert" className="border-amber-300 bg-amber-50 text-xs text-amber-950">
          <p className="font-semibold">Some items were refused:</p>
          <ul className="mt-1 list-disc pl-4">
            {bulkErrors.map((msg) => (
              <li key={msg}>{msg}</li>
            ))}
          </ul>
        </Card>
      )}

      {batch && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-2" role="tablist" aria-label="Batch filters">
              {(
                [
                  ['all', `All (${batch.counts.all})`],
                  ['needs_attention', `Needs attention (${batch.counts.needs_attention})`],
                  ['clean', `Clean (${batch.counts.clean})`],
                  ['duplicates', `Duplicates (${batch.counts.duplicates})`],
                  ['failed_blocked', `Failed/Blocked (${batch.counts.failed_blocked})`],
                ] as const
              ).map(([key, label]) => (
                <Button
                  key={key}
                  type="button"
                  size="sm"
                  variant={filter === key ? 'default' : 'outline'}
                  onClick={() => {
                    setFilter(key)
                    setActiveIndex(0)
                  }}
                >
                  {label}
                </Button>
              ))}
            </div>

            {allowReview && (
              <div className="flex flex-wrap gap-2">
                <Button type="button" size="sm" variant="outline" onClick={handleSelectAllClean}>
                  Select all clean
                </Button>
                {bulkApproveEnabled && selectedIds.length > 0 && (
                  <Button
                    type="button"
                    size="sm"
                    disabled={busy}
                    onClick={() => setShowApproveConfirm(true)}
                  >
                    Approve selected ({selectedIds.length})
                  </Button>
                )}
                {selectedIds.length > 0 && (
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => setRejectModalTasks(selectedIds)}
                  >
                    Reject selected ({selectedIds.length})
                  </Button>
                )}
              </div>
            )}
          </div>

          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs uppercase text-slate-600">
                <tr>
                  <th className="px-3 py-2">Sel</th>
                  <th className="px-3 py-2">File / Status</th>
                  <th className="px-3 py-2">Supplier / Invoice</th>
                  <th className="px-3 py-2">Date</th>
                  <th className="px-3 py-2">Total</th>
                  <th className="px-3 py-2">Flags</th>
                  <th className="px-3 py-2 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {filteredItems.map((item, idx) => {
                  const tid = item.review_task_id
                  const isChecked = Boolean(tid && selectedIds.includes(tid))
                  const isActive = idx === activeIndex
                  const isExpanded = Boolean(expandedIds[item.document_id])
                  return (
                    <Fragment key={item.document_id}>
                      <tr
                        className={isActive ? 'bg-slate-50' : undefined}
                        onClick={() => setActiveIndex(idx)}
                      >
                        <td className="px-3 py-2 align-top">
                          <input
                            type="checkbox"
                            aria-label={`Select ${item.filename}`}
                            disabled={!tid || item.status !== 'NEEDS_REVIEW' || item.review_task_claimed_by_other}
                            checked={isChecked}
                            onChange={(e) => {
                              if (!tid) return
                              setSelectedIds((prev) =>
                                e.target.checked ? [...prev, tid] : prev.filter((id) => id !== tid),
                              )
                            }}
                          />
                        </td>
                        <td className="px-3 py-2 align-top">
                          <div className="font-medium text-slate-900">{item.filename}</div>
                          <div className="mt-1 flex flex-wrap items-center gap-2">
                            <StatusBadge status={item.status} />
                            {item.is_clean && (
                              <span className="text-xs text-emerald-700">Clean</span>
                            )}
                            {!item.is_clean && item.status === 'NEEDS_REVIEW' && item.attention_reason && (
                              <span className="text-xs text-amber-900">{item.attention_reason}</span>
                            )}
                            {item.review_task_claimed_by_other && (
                              <span className="text-xs text-amber-900">
                                Being reviewed by someone else
                              </span>
                            )}
                          </div>
                          {item.status === 'PASSWORD_REQUIRED' && (
                            <InlinePasswordUnlock
                              documentId={item.document_id}
                              onUnlocked={async () => {
                                await fetchBatch()
                              }}
                            />
                          )}
                          {(item.status === 'QUARANTINED' || item.status === 'EGRESS_BLOCKED') && (
                            <p className="mt-1 text-xs text-red-700">
                              {item.failure_reason ?? item.status}
                              {item.status === 'EGRESS_BLOCKED' && (
                                <>
                                  {' — '}
                                  <Link to="/admin/queues" className="underline">
                                    Open Queues to release
                                  </Link>
                                </>
                              )}
                            </p>
                          )}
                        </td>
                        <td className="px-3 py-2 align-top">
                          <div>{item.supplier ?? '—'}</div>
                          <div className="text-xs text-slate-500">{item.invoice_number ?? '—'}</div>
                        </td>
                        <td className="px-3 py-2 align-top text-xs">{item.date ?? '—'}</td>
                        <td className="px-3 py-2 align-top font-mono text-xs">
                          {item.currency ? `${item.currency} ` : ''}
                          {item.total ?? '—'}
                          {item.tax_total && (
                            <div className="text-slate-500">Tax: {item.tax_total}</div>
                          )}
                        </td>
                        <td className="px-3 py-2 align-top text-xs">
                          <div>
                            H:{item.hard_flag_count} S:{item.soft_flag_count} NE:{item.not_evaluated_flag_count}
                          </div>
                          {item.lowest_field_confidence !== null && (
                            <div className="text-slate-500">
                              Min conf: {item.lowest_field_confidence.toFixed(2)}
                            </div>
                          )}
                        </td>
                        <td className="px-3 py-2 align-top text-right space-x-1">
                          {allowReview && item.is_clean && tid && (
                            <Button
                              type="button"
                              size="sm"
                              disabled={busy}
                              onClick={() => void handleBulkSubmit([tid], 'approve')}
                            >
                              Approve
                            </Button>
                          )}
                          {allowReview &&
                            item.status === 'NEEDS_REVIEW' &&
                            tid &&
                            !item.review_task_claimed_by_other && (
                              <Button
                                type="button"
                                size="sm"
                                variant="outline"
                                disabled={busy}
                                onClick={() => setRejectModalTasks([tid])}
                              >
                                Reject
                              </Button>
                            )}
                          {tid && (
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              onClick={() => navigate(`/review/${tid}?batch=${batchId}`)}
                            >
                              Open
                            </Button>
                          )}
                          <Button
                            type="button"
                            size="sm"
                            variant="outline"
                            onClick={() =>
                              setExpandedIds((prev) => ({
                                ...prev,
                                [item.document_id]: !prev[item.document_id],
                              }))
                            }
                          >
                            {isExpanded ? 'Hide' : 'Details'}
                          </Button>
                        </td>
                      </tr>
                      {isExpanded && (
                        <tr key={`${item.document_id}-details`} className="bg-slate-50/70">
                          <td colSpan={7} className="px-4 py-3 text-xs">
                            <div className="space-y-1">
                              <div>
                                <strong>Flags ({item.issues.length}):</strong>{' '}
                                {item.issues.length === 0
                                  ? 'None'
                                  : item.issues
                                      .map((iss) => `[${iss.severity}] ${iss.rule_id}: ${iss.message}`)
                                      .join(' · ')}
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  )
                })}
              </tbody>
            </table>
          </div>
        </>
      )}

      {loading && !batch && <Card role="status">Loading batch...</Card>}

      {showApproveConfirm && (
        <div role="dialog" aria-modal="true" aria-label="Confirm bulk approve" className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <Card className="w-full max-w-md space-y-4 bg-white p-6">
            <h2 className="text-lg font-semibold text-slate-900">Confirm bulk approve</h2>
            <p className="text-sm text-slate-700">
              Approve {selectedItems.length} selected invoice{selectedItems.length === 1 ? '' : 's'}?
            </p>
            {currencyTotals.length > 0 && (
              <ul className="list-disc pl-5 text-sm font-mono text-slate-800">
                {currencyTotals.map((t) => (
                  <li key={t.currency}>
                    {t.currency}: {t.total}
                  </li>
                ))}
              </ul>
            )}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setShowApproveConfirm(false)}>
                Cancel
              </Button>
              <Button
                type="button"
                disabled={busy}
                onClick={() => void handleBulkSubmit(selectedIds, 'approve')}
              >
                Confirm Approve
              </Button>
            </div>
          </Card>
        </div>
      )}

      {rejectModalTasks && (
        <div role="dialog" aria-modal="true" aria-label="Reject reason" className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
          <Card className="w-full max-w-md space-y-4 bg-white p-6">
            <h2 className="text-lg font-semibold text-slate-900">Reject selected</h2>
            <label className="block text-sm text-slate-700">
              Reason
              <select
                aria-label="Reject reason"
                value={rejectReason}
                onChange={(e) => setRejectReason(e.target.value as RejectReasonCode)}
                className="mt-1 block w-full rounded border border-slate-300 bg-white px-3 py-2 text-sm"
              >
                {REJECT_REASONS.map((r) => (
                  <option key={r.value} value={r.value}>
                    {r.label}
                  </option>
                ))}
              </select>
            </label>
            <div className="flex justify-end gap-2">
              <Button type="button" variant="outline" onClick={() => setRejectModalTasks(null)}>
                Cancel
              </Button>
              <Button
                type="button"
                disabled={busy}
                onClick={() => void handleBulkSubmit(rejectModalTasks, 'reject', rejectReason)}
              >
                Confirm Reject
              </Button>
            </div>
          </Card>
        </div>
      )}
    </main>
  )
}
