import { Badge } from '@/components/ui/badge'

interface StatusBadgeProps {
  status: string
}

const STATUS_VARIANTS: Record<string, 'default' | 'warning' | 'destructive' | 'success'> = {
  APPROVED: 'success',
  resolved: 'success',
  NEEDS_REVIEW: 'warning',
  open: 'warning',
  claimed: 'warning',
  QUARANTINED: 'destructive',
  EGRESS_BLOCKED: 'warning',
  REJECTED: 'destructive',
}

export function StatusBadge({ status }: StatusBadgeProps) {
  const variant = STATUS_VARIANTS[status] ?? 'default'
  return <Badge variant={variant}>{status}</Badge>
}
