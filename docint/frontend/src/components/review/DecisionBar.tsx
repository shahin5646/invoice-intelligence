import { useState } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

interface DecisionBarProps {
  hasHardRuleFailure: boolean
  noDataExtracted?: boolean
  submitting?: boolean
  conflictMessage?: string | null
  onReload?: () => void
  onApprove: (overrideReason: string) => void
  onReject: () => void
}

export function DecisionBar({
  hasHardRuleFailure,
  noDataExtracted = false,
  submitting = false,
  conflictMessage = null,
  onReload,
  onApprove,
  onReject,
}: DecisionBarProps) {
  const [overrideReason, setOverrideReason] = useState('')
  const approveBlocked =
    noDataExtracted || (hasHardRuleFailure && overrideReason.trim().length === 0)

  return (
    <section aria-label="Decision actions" className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      {conflictMessage && (
        <div role="alert" className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-950">
          <p>{conflictMessage}</p>
          {onReload && (
            <Button type="button" size="sm" variant="outline" className="mt-2" onClick={onReload}>
              Reload task
            </Button>
          )}
        </div>
      )}

      {noDataExtracted ? (
        <p role="alert" className="text-xs font-medium text-red-800">
          Cannot approve: no data extracted. Reject or re-run with OCR.
        </p>
      ) : (
        hasHardRuleFailure && (
          <div>
            <label htmlFor="override-reason" className="block text-xs font-medium text-red-800">
              Hard rule failing — enter an override reason to approve
            </label>
            <Input
              id="override-reason"
              placeholder="Reason for overriding failing hard rule"
              value={overrideReason}
              onChange={(e) => setOverrideReason(e.target.value)}
              className="mt-1"
            />
          </div>
        )
      )}

      <div className="flex flex-wrap items-center justify-end gap-3">
        <Button type="button" variant="destructive" disabled={submitting} onClick={onReject}>
          Reject
        </Button>
        <Button
          type="button"
          disabled={submitting || approveBlocked}
          onClick={() => onApprove(overrideReason.trim())}
        >
          {submitting ? 'Saving...' : 'Approve'}
        </Button>
      </div>
    </section>
  )
}
