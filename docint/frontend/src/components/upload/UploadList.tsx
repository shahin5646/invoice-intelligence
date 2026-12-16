import { useState, type FormEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import type { DocumentDetailResponse } from '@/lib/api'

export interface UploadEntry {
  localId: string
  filename: string
  file?: File
  progressPct?: number
  documentId?: string
  status: string
  duplicate?: boolean
  error?: string
  pollErrorRetryable?: boolean
  failureReason?: string | null
  reviewTaskId?: string | null
  reviewTaskClaimedByOther?: boolean
  pollTimedOut?: boolean
  existingDocument?: DocumentDetailResponse
}

function PasswordUnlockForm({
  onSubmit,
}: {
  onSubmit: (password: string) => Promise<void>
}) {
  const [password, setPassword] = useState('')
  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit(e: FormEvent) {
    e.preventDefault()
    if (!password || submitting) return
    const secret = password
    setPassword('')
    setSubmitting(true)
    try {
      await onSubmit(secret)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <form onSubmit={(e) => void handleSubmit(e)} className="mt-2 flex flex-wrap items-center gap-2">
      <input
        type="password"
        value={password}
        onChange={(e) => setPassword(e.target.value)}
        placeholder="Enter PDF password"
        aria-label="PDF password"
        autoComplete="off"
        className="min-h-[38px] rounded border border-slate-300 bg-white px-2.5 text-xs text-slate-900"
      />
      <Button type="submit" size="sm" disabled={submitting || !password}>
        {submitting ? 'Unlocking...' : 'Unlock PDF'}
      </Button>
    </form>
  )
}

export function UploadList({
  entries,
  onUnlockPdf,
  onReviewNow,
  onRetryPoll,
  onRetryUpload,
  allowReview = true,
}: {
  entries: UploadEntry[]
  onUnlockPdf?: (localId: string, documentId: string, password: string) => Promise<void>
  onReviewNow?: (documentId: string, reviewTaskId?: string | null) => Promise<void> | void
  onRetryPoll?: (localId: string, documentId: string) => void
  onRetryUpload?: (entry: UploadEntry) => void
  allowReview?: boolean
}) {
  if (entries.length === 0) return null

  return (
    <div className="space-y-3" aria-live="polite">
      {entries.map((entry) => {
        const badgeVariant =
          entry.error || entry.status === 'QUARANTINED' || entry.status === 'REJECTED'
            ? 'destructive'
            : entry.duplicate ||
                entry.status === 'PASSWORD_REQUIRED' ||
                entry.status === 'EGRESS_BLOCKED' ||
                entry.status === 'NEEDS_REVIEW'
              ? 'warning'
              : 'success'

        return (
          <Card key={entry.localId} className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <p className="text-sm font-medium text-slate-900">{entry.filename}</p>
              {entry.documentId && (
                <p className="text-xs text-slate-500">Document ID: {entry.documentId}</p>
              )}
              {entry.progressPct !== undefined &&
                (entry.status === 'HASHING' || entry.status === 'UPLOADING') && (
                  <p className="text-xs text-slate-600">Progress: {entry.progressPct}%</p>
                )}
              {entry.duplicate && (
                <p className="text-xs text-amber-800">
                  Duplicate file detected — opened existing document ({entry.status}).
                </p>
              )}
              {entry.pollTimedOut && (
                <p className="text-xs text-slate-700">
                  Still processing; check the Review queue
                </p>
              )}
              {entry.status === 'QUARANTINED' && (
                <p className="text-xs text-red-700">
                  {entry.failureReason || 'Document quarantined.'}
                </p>
              )}
              {entry.status === 'EGRESS_BLOCKED' && (
                <p className="text-xs text-amber-900">
                  {entry.failureReason ||
                    'Blocked by data-egress policy (Q4): remote model endpoint is not approved.'}
                </p>
              )}
              {entry.status === 'PASSWORD_REQUIRED' && entry.documentId && onUnlockPdf && (
                <PasswordUnlockForm
                  onSubmit={(pwd) => onUnlockPdf(entry.localId, entry.documentId!, pwd)}
                />
              )}
              {entry.error && (
                <div role="alert" className="flex flex-wrap items-center gap-2 text-xs text-red-700">
                  <span>{entry.error}</span>
                  {entry.pollErrorRetryable && entry.documentId && onRetryPoll && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => onRetryPoll(entry.localId, entry.documentId!)}
                    >
                      Retry
                    </Button>
                  )}
                  {!entry.pollErrorRetryable && entry.status === 'ERROR' && entry.file && onRetryUpload && (
                    <Button
                      type="button"
                      size="sm"
                      variant="outline"
                      onClick={() => onRetryUpload(entry)}
                    >
                      Retry upload
                    </Button>
                  )}
                </div>
              )}
            </div>
            <div className="flex items-center gap-2 self-start sm:self-center">
              {entry.status === 'NEEDS_REVIEW' && entry.reviewTaskClaimedByOther ? (
                <span className="text-xs text-amber-900">Being reviewed by someone else</span>
              ) : (
                entry.status === 'NEEDS_REVIEW' &&
                allowReview &&
                entry.documentId &&
                onReviewNow && (
                  <Button
                    type="button"
                    size="sm"
                    onClick={() => void onReviewNow(entry.documentId!, entry.reviewTaskId)}
                  >
                    Review now
                  </Button>
                )
              )}
              <Badge variant={badgeVariant}>{entry.status}</Badge>
            </div>
          </Card>
        )
      })}
    </div>
  )
}
