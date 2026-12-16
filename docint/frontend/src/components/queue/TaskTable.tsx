import { Link } from 'react-router'
import { StatusBadge } from '@/components/queue/StatusBadge'
import { Badge } from '@/components/ui/badge'
import type { ReviewTaskSummary } from '@/lib/api'

interface TaskTableProps {
  items: ReviewTaskSummary[]
}

export function TaskTable({ items }: TaskTableProps) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-600">
          <tr>
            <th className="px-4 py-3">Document</th>
            <th className="px-4 py-3">Type</th>
            <th className="px-4 py-3">Level</th>
            <th className="px-4 py-3">Flags</th>
            <th className="px-4 py-3">Status</th>
            <th className="px-4 py-3 text-right">Action</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200">
          {items.map((task) => (
            <tr key={task.id} className="hover:bg-slate-50">
              <td className="px-4 py-3 font-mono text-xs text-slate-900">{task.document_id}</td>
              <td className="px-4 py-3 text-slate-700">
                {task.doc_type ?? 'unknown'}
                {task.jurisdiction ? ` (${task.jurisdiction})` : ''}
              </td>
              <td className="px-4 py-3 text-slate-700">
                {task.level >= 2 ? 'L2 Approver' : 'L1 Reviewer'}
              </td>
              <td className="px-4 py-3">
                {task.flagged.length > 0 ? (
                  <div className="flex flex-wrap gap-1">
                    {task.flagged.map((flag) => (
                      <Badge key={flag} variant="warning">
                        {flag}
                      </Badge>
                    ))}
                  </div>
                ) : (
                  <span className="text-slate-400">None</span>
                )}
              </td>
              <td className="px-4 py-3">
                <StatusBadge status={task.document_status} />
              </td>
              <td className="px-4 py-3 text-right">
                <Link
                  to={`/review/${task.id}`}
                  className="font-medium text-slate-900 underline underline-offset-2 hover:text-slate-700"
                >
                  {task.status === 'resolved' ? 'View (resolved)' : 'Open review'}
                </Link>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
