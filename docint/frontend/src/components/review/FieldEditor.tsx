import { useState, type FormEvent } from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { CorrectionInput, ReasonCode } from '@/lib/api'

const REASON_OPTIONS: Array<{ value: ReasonCode; label: string }> = [
  { value: 'ocr_misread', label: 'OCR misread' },
  { value: 'wrong_field', label: 'Wrong field' },
  { value: 'missing', label: 'Missing' },
  { value: 'hallucinated', label: 'Hallucinated' },
  { value: 'other', label: 'Other' },
]

interface FieldEditorProps {
  fieldPath: string
  initialValue: string
  onSave: (correction: CorrectionInput) => void
  onCancel: () => void
}

export function FieldEditor({ fieldPath, initialValue, onSave, onCancel }: FieldEditorProps) {
  const [value, setValue] = useState(initialValue)
  const [reasonCode, setReasonCode] = useState<ReasonCode | ''>('')
  const [error, setError] = useState<string | null>(null)

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!reasonCode) {
      setError('Select a reason code before saving.')
      return
    }
    setError(null)
    onSave({ field_path: fieldPath, new_value: value, reason_code: reasonCode })
  }

  return (
    <form onSubmit={handleSubmit} className="mt-2 space-y-2 rounded-md border border-slate-200 bg-slate-50 p-3">
      <div>
        <label htmlFor={`edit-val-${fieldPath}`} className="block text-xs font-medium text-slate-700">
          Corrected value for {fieldPath}
        </label>
        <Input
          id={`edit-val-${fieldPath}`}
          value={value}
          onChange={(e) => setValue(e.target.value)}
          className="mt-1 font-mono"
        />
      </div>
      <div>
        <label htmlFor={`edit-reason-${fieldPath}`} className="block text-xs font-medium text-slate-700">
          Reason code
        </label>
        <select
          id={`edit-reason-${fieldPath}`}
          value={reasonCode}
          onChange={(e) => setReasonCode(e.target.value as ReasonCode | '')}
          className="mt-1 h-9 w-full rounded-md border border-slate-300 bg-white px-2 text-sm text-slate-900"
        >
          <option value="">Select reason...</option>
          {REASON_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      </div>
      {error && (
        <p role="alert" className="text-xs text-red-700">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={!reasonCode}>
          Save edit
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  )
}
