import { Badge } from '@/components/ui/badge'
import type { ReviewField, RuleIssue } from '@/lib/api'

interface FieldValueProps {
  field: ReviewField
  issues?: RuleIssue[]
}

export function FieldValue({ field, issues = [] }: FieldValueProps) {
  const displayValue = field.value ?? '—'
  return (
    <div className="space-y-1">
      <div className="flex flex-wrap items-center gap-2">
        <span data-testid={`field-value-${field.path}`} className="font-mono text-sm text-slate-900">
          {displayValue}
        </span>
        {field.currency && field.value !== null && (
          <span className="text-xs text-slate-500">{field.currency}</span>
        )}
        <Badge variant={field.source === 'human' ? 'success' : 'default'}>{field.source}</Badge>
        {field.flags.map((flag) => (
          <Badge key={flag} variant="warning">
            {flag}
          </Badge>
        ))}
      </div>
      {field.printed !== null && field.printed !== field.value && (
        <p className="text-xs text-slate-500">Printed: {field.printed}</p>
      )}
      {field.evidence.length === 0 && field.source !== 'human' && (
        <p className="text-xs text-amber-800">No evidence box</p>
      )}
      {issues.map((issue) => {
        const tone =
          issue.severity === 'hard'
            ? 'font-medium text-red-700'
            : issue.severity === 'not_evaluated'
              ? 'text-slate-700'
              : 'text-amber-800'
        return (
          <p key={`${issue.rule_id}-${issue.message}`} role="note" className={`text-xs ${tone}`}>
            {issue.rule_id}
            {issue.severity === 'not_evaluated' ? ' [not evaluated]' : ''}: {issue.message}
          </p>
        )
      })}
    </div>
  )
}
