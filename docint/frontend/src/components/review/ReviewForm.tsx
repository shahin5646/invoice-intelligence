import { useRef, useState, type KeyboardEvent } from 'react'
import { FieldEditor } from '@/components/review/FieldEditor'
import { FieldValue } from '@/components/review/FieldValue'
import { Button } from '@/components/ui/button'
import type { CorrectionInput, ReviewField, RuleIssue } from '@/lib/api'

interface ReviewFormProps {
  fields: ReviewField[]
  issues: RuleIssue[]
  selectedPath: string | null
  corrections: Record<string, CorrectionInput>
  readOnly?: boolean
  onSelectField: (field: ReviewField) => void
  onSaveCorrection: (correction: CorrectionInput) => void
}

export function ReviewForm({
  fields,
  issues,
  selectedPath,
  corrections,
  readOnly = false,
  onSelectField,
  onSaveCorrection,
}: ReviewFormProps) {
  const [editingPath, setEditingPath] = useState<string | null>(null)
  const [acceptedPaths, setAcceptedPaths] = useState<Record<string, boolean>>({})
  const rowRefs = useRef<Record<string, HTMLDivElement | null>>({})

  const flaggedFields = fields.filter((f) => f.flags.length > 0)

  function focusNextFlagged(currentPath: string) {
    const idx = flaggedFields.findIndex((f) => f.path === currentPath)
    if (idx >= 0 && idx + 1 < flaggedFields.length) {
      const next = flaggedFields[idx + 1]
      onSelectField(next)
      rowRefs.current[next.path]?.focus()
    }
  }

  function handleFieldKeyDown(event: KeyboardEvent<HTMLDivElement>, field: ReviewField) {
    if (readOnly || editingPath === field.path) return
    if (event.key === 'Enter') {
      event.preventDefault()
      setAcceptedPaths((prev) => ({ ...prev, [field.path]: true }))
      focusNextFlagged(field.path)
    }
  }

  return (
    <div className="space-y-3" aria-label="Extracted fields">
      {fields.map((field) => {
        const pending = corrections[field.path]
        const effectiveField: ReviewField = pending
          ? { ...field, value: String(pending.new_value ?? ''), source: 'human', flags: [] }
          : field
        const fieldIssues = issues.filter((i) => i.fields.includes(field.path))
        const isFlagged = field.flags.length > 0 || fieldIssues.length > 0
        const isSelected = selectedPath === field.path

        return (
          <div
            key={field.path}
            ref={(el) => {
              rowRefs.current[field.path] = el
            }}
            tabIndex={0}
            data-testid={`field-row-${field.path}`}
            data-flagged={isFlagged ? 'true' : 'false'}
            data-accepted={acceptedPaths[field.path] ? 'true' : 'false'}
            onFocus={() => onSelectField(field)}
            onClick={() => onSelectField(field)}
            onKeyDown={(e) => handleFieldKeyDown(e, field)}
            className={`rounded-lg border p-3 outline-none transition-colors focus-visible:ring-2 focus-visible:ring-slate-900 ${
              isSelected
                ? 'border-slate-900 bg-slate-50'
                : isFlagged
                  ? 'border-amber-300 bg-amber-50/40'
                  : 'border-slate-200 bg-white'
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0 flex-1">
                <p className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                  {field.path}
                </p>
                <FieldValue field={effectiveField} issues={fieldIssues} />
              </div>
              {!readOnly && (
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  onClick={(e) => {
                    e.stopPropagation()
                    onSelectField(field)
                    setEditingPath(field.path)
                  }}
                >
                  Edit
                </Button>
              )}
            </div>
            {!readOnly && editingPath === field.path && (
              <FieldEditor
                fieldPath={field.path}
                initialValue={effectiveField.value ?? ''}
                onSave={(corr) => {
                  onSaveCorrection(corr)
                  setEditingPath(null)
                }}
                onCancel={() => setEditingPath(null)}
              />
            )}
          </div>
        )
      })}
    </div>
  )
}
