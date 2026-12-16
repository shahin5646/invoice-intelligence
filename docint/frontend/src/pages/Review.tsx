import { useEffect, useRef, useState } from 'react'
import { Navigate, useLocation, useNavigate, useParams, useSearchParams } from 'react-router'
import { DecisionBar } from '@/components/review/DecisionBar'
import { LineItemTable } from '@/components/review/LineItemTable'
import { PageOverlay } from '@/components/review/PageOverlay'
import { ReviewForm } from '@/components/review/ReviewForm'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { ApiError, api, type CorrectionInput, type ReviewField, type ReviewTaskDetail } from '@/lib/api'

export function ReviewPage() {
  const { taskId = '' } = useParams()
  const navigate = useNavigate()
  const location = useLocation()
  const [searchParams] = useSearchParams()
  const batchParam = searchParams.get('batch')
  const isBatchRoute = batchParam === '1'
  const isBatchListDetail = Boolean(batchParam && batchParam !== '1')
  const uploadBatchDocIds = (location.state as { uploadBatchDocIds?: string[] } | null)
    ?.uploadBatchDocIds
  const [task, setTask] = useState<ReviewTaskDetail | null>(null)
  const [pageUrl, setPageUrl] = useState<string | null>(null)
  const [page, setPage] = useState(1)
  const [selectedField, setSelectedField] = useState<ReviewField | null>(null)
  const [corrections, setCorrections] = useState<Record<string, CorrectionInput>>({})
  const [loading, setLoading] = useState(true)
  const [reloadKey, setReloadKey] = useState(0)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [conflictMessage, setConflictMessage] = useState<string | null>(null)
  const [batchDone, setBatchDone] = useState<{
    decision: 'approve' | 'reject'
    remainingDocIds: string[]
  } | null>(null)
  const [activeSeconds, setActiveSeconds] = useState(0)
  const activeSecondsRef = useRef(0)

  useEffect(() => {
    if (!taskId || (isBatchRoute && !Array.isArray(uploadBatchDocIds))) return
    let active = true
    api
      .getReviewTask(taskId)
      .then(async (detail) => {
        if (!active) return
        setBatchDone(null)
        setCorrections({})
        activeSecondsRef.current = 0
        setActiveSeconds(0)
        setTask(detail)
        const firstFlagged = detail.fields.find((f) => f.flags.length > 0) ?? detail.fields[0] ?? null
        setSelectedField(firstFlagged)
        const firstPage = firstFlagged?.evidence[0]?.page ?? 1
        setPage(firstPage)
        try {
          const img = await api.getDocumentPageUrl(detail.document_id, firstPage)
          if (active) setPageUrl(img.url)
        } catch {
          if (active) setPageUrl(null)
        }
        if (active) {
          setError(null)
          setLoading(false)
        }
      })
      .catch((err: unknown) => {
        if (!active) return
        if (err instanceof ApiError && err.status === 403) {
          setError('You do not have the reviewer role required to review this document.')
        } else {
          setError(err instanceof ApiError ? err.detail : 'Failed to load review task')
        }
        setLoading(false)
      })
    return () => {
      active = false
    }
  }, [taskId, reloadKey, isBatchRoute, uploadBatchDocIds])

  function reloadTask() {
    setLoading(true)
    setError(null)
    setReloadKey((k) => k + 1)
  }

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') {
        activeSecondsRef.current += 1
        setActiveSeconds(activeSecondsRef.current)
      }
    }, 1000)
    return () => window.clearInterval(timer)
  }, [])

  async function handleSelectField(field: ReviewField) {
    setSelectedField(field)
    const targetPage = field.evidence[0]?.page
    if (task && targetPage && targetPage !== page) {
      setPage(targetPage)
      try {
        const img = await api.getDocumentPageUrl(task.document_id, targetPage)
        setPageUrl(img.url)
      } catch {
        setPageUrl(null)
      }
    }
  }

  async function handleSubmitDecision(decision: 'approve' | 'reject', overrideReason?: string) {
    if (!task) return
    setSubmitting(true)
    setError(null)
    setConflictMessage(null)
    try {
      await api.submitDecision(task.id, {
        version: task.version,
        decision,
        corrections: Object.values(corrections),
        override_reason: overrideReason || null,
        active_seconds: activeSecondsRef.current,
      })
      if (isBatchListDetail && batchParam) {
        navigate(`/review?batch=${batchParam}`, { replace: true })
      } else if (Array.isArray(uploadBatchDocIds)) {
        if (uploadBatchDocIds.length === 0) {
          navigate('/upload', { replace: true })
        } else {
          setBatchDone({ decision, remainingDocIds: uploadBatchDocIds })
        }
      } else {
        navigate('/queue', { replace: true })
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        reloadTask()
        setConflictMessage('Task changed while you were reviewing. Reloaded latest version — review before submitting again.')
      } else {
        setError(err instanceof ApiError ? err.detail : 'Failed to submit decision')
      }
    } finally {
      setSubmitting(false)
    }
  }

  async function handleNextFromBatch() {
    if (!batchDone) return
    setSubmitting(true)
    setError(null)
    try {
      for (let i = 0; i < batchDone.remainingDocIds.length; i++) {
        const docId = batchDone.remainingDocIds[i]
        try {
          const doc = await api.getDocument(docId)
          if (doc.status !== 'NEEDS_REVIEW' || !doc.review_task_id) {
            continue
          }
          navigate(`/review/${doc.review_task_id}?batch=1`, {
            state: { uploadBatchDocIds: batchDone.remainingDocIds.slice(i + 1) },
          })
          return
        } catch (err) {
          if (err instanceof ApiError && err.status === 404) {
            continue
          }
          throw err
        }
      }
      navigate('/upload', { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Failed to load next document')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleTreatAsInvoice() {
    if (!task) return
    setSubmitting(true)
    setError(null)
    try {
      await api.reclassifyDocument(task.document_id, 'invoice')
      navigate('/queue', { replace: true })
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Failed to reclassify document')
    } finally {
      setSubmitting(false)
    }
  }

  if (isBatchRoute && !Array.isArray(uploadBatchDocIds)) {
    return <Navigate to="/upload" replace />
  }

  if (loading && !task) {
    return (
      <main className="mx-auto max-w-6xl p-6">
        <Card role="status">Loading review task...</Card>
      </main>
    )
  }

  if (!task) {
    return (
      <main className="mx-auto max-w-6xl p-6">
        <Card role="alert" className="border-red-300 bg-red-50">
          {error ?? 'Review task not found.'}
        </Card>
      </main>
    )
  }

  if (batchDone) {
    return (
      <main className="mx-auto max-w-3xl space-y-4 p-6">
        <Card role="status" aria-live="polite" className="space-y-4 p-6">
          <h1 className="text-lg font-semibold text-slate-900">
            Document {batchDone.decision === 'approve' ? 'approved' : 'rejected'}.
          </h1>
          <p className="text-sm text-slate-600">
            {batchDone.remainingDocIds.length} document
            {batchDone.remainingDocIds.length === 1 ? '' : 's'} remaining from this upload.
          </p>
          {error && (
            <p role="alert" className="text-sm text-red-700">
              {error}
            </p>
          )}
          <div className="flex flex-wrap gap-3">
            <Button
              type="button"
              disabled={submitting}
              onClick={() => void handleNextFromBatch()}
            >
              Next document from this upload
            </Button>
            <Button
              type="button"
              variant="outline"
              disabled={submitting}
              onClick={() => navigate('/upload', { replace: true })}
            >
              Back to Upload
            </Button>
          </div>
        </Card>
      </main>
    )
  }

  const isNonInvoice = task.document.doc_type === 'non_invoice'
  const isResolved = task.status === 'resolved'
  const noDataExtracted =
    task.document.failure_reason === 'scanned document; OCR is off in demo mode' ||
    (task.data !== null && task.data !== undefined && Object.keys(task.data).length === 0) ||
    task.issues.some((i) => i.severity === 'hard' && i.message === 'no data extracted')
  const hasHardRuleFailure = task.issues.some((i) => i.severity === 'hard')
  const lineItems = Array.isArray(task.data?.line_items)
    ? (task.data.line_items as Array<Record<string, unknown>>)
    : []

  return (
    <main className="mx-auto max-w-6xl space-y-4 p-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-xl font-semibold text-slate-900">
          Review Document {task.document_id}
        </h1>
        <p className="text-xs text-slate-600" aria-live="off">
          Active time: {activeSeconds}s · Version {task.version}
        </p>
      </div>

      {error && (
        <Card role="alert" className="border-red-300 bg-red-50 text-sm text-red-900">
          {error}
        </Card>
      )}

      <div className="grid gap-6 lg:grid-cols-2">
        <PageOverlay
          imageUrl={pageUrl}
          page={page}
          boxes={selectedField?.evidence ?? []}
          onPageChange={setPage}
        />
        <div className="space-y-4">
          {isResolved && (
            <Card role="status" className="border-slate-300 bg-slate-50 p-3 text-sm text-slate-800">
              This review task is already resolved (document status:{' '}
              <strong>{task.document.status}</strong>, read-only).
            </Card>
          )}
          {isNonInvoice ? (
            <Card
              role="region"
              aria-label="Non-invoice classification"
              className="space-y-4 border-amber-300 bg-amber-50 p-4 text-sm text-amber-950"
            >
              <p className="font-medium">
                This document was classified as not an invoice.
              </p>
              <p className="text-xs text-amber-900">
                No invoice fields were extracted. Reject the document, or force invoice extraction and re-run.
              </p>
              {!isResolved && (
                <div className="flex flex-wrap gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={submitting}
                    onClick={() => void handleSubmitDecision('reject')}
                  >
                    Reject
                  </Button>
                  <Button
                    type="button"
                    disabled={submitting}
                    onClick={() => void handleTreatAsInvoice()}
                  >
                    Treat as invoice and extract
                  </Button>
                </div>
              )}
            </Card>
          ) : (
            <>
              <ReviewForm
                fields={task.fields}
                issues={task.issues}
                selectedPath={selectedField?.path ?? null}
                corrections={corrections}
                readOnly={isResolved}
                onSelectField={(f) => void handleSelectField(f)}
                onSaveCorrection={(corr) =>
                  setCorrections((prev) => ({ ...prev, [corr.field_path]: corr }))
                }
              />
              <LineItemTable items={lineItems} />
              {!isResolved && (
                <DecisionBar
                  hasHardRuleFailure={hasHardRuleFailure}
                  noDataExtracted={noDataExtracted}
                  submitting={submitting}
                  conflictMessage={conflictMessage}
                  onReload={reloadTask}
                  onApprove={(reason) => void handleSubmitDecision('approve', reason)}
                  onReject={() => void handleSubmitDecision('reject')}
                />
              )}
            </>
          )}
        </div>
      </div>
    </main>
  )
}
