import { getToken } from '@/lib/auth'
import { env } from '@/lib/env'

export type DocumentStatus =
  | 'AWAITING_UPLOAD'
  | 'QUEUED'
  | 'PROCESSING'
  | 'NEEDS_REVIEW'
  | 'APPROVED'
  | 'REJECTED'
  | 'QUARANTINED'
  | 'EGRESS_BLOCKED'
  | 'PASSWORD_REQUIRED'

export type DocType = 'invoice' | 'bank_statement' | 'contract' | 'other'
export type ReasonCode = 'ocr_misread' | 'wrong_field' | 'missing' | 'hallucinated' | 'other'
export type RejectReasonCode =
  | 'not_an_invoice'
  | 'duplicate'
  | 'unreadable'
  | 'wrong_company'
  | 'other'

export interface LoginResponse {
  access_token: string
  token_type: string
  tenant_id: string
  role: string
}

export interface RegisterDocumentRequest {
  sha256: string
  size_bytes: number
  filename: string
  content_type?: string
  upload_batch_id?: string
}

export interface RegisterDocumentResponse {
  document_id: string
  status: DocumentStatus
  duplicate: boolean
  file_key: string
  upload_url: string | null
}

export interface CompleteDocumentResponse {
  document_id: string
  status: DocumentStatus
}

export interface EvidenceBox {
  page: number
  line_id: string
  bbox: [number, number, number, number]
}

export interface RuleIssue {
  rule_id: string
  severity: 'hard' | 'soft' | 'not_evaluated' | string
  fields: string[]
  message: string
}

export interface ReviewField {
  path: string
  value: string | null
  printed: string | null
  currency: string | null
  evidence: EvidenceBox[]
  flags: string[]
  source: 'model' | 'human' | string
}

export interface DocumentDetailResponse {
  document_id: string
  status: DocumentStatus
  doc_type: string | null
  jurisdiction: string | null
  currency: string | null
  current_run: number
  failure_reason: string | null
  review_task_id?: string | null
  review_task_claimed_by_other?: boolean
  extraction: {
    id: string
    stage: string
    revision: number
    schema_version: string
    prompt_version: string
    model: string
    data: Record<string, unknown>
    signals: Record<string, unknown>
  } | null
  issues: RuleIssue[]
  audit_summary: Array<{
    actor_type: string
    actor_id: string | null
    action: string
    ts: string
    payload: Record<string, unknown>
  }>
}

export interface PageUrlResponse {
  document_id: string
  page: number
  url: string
  expires_in: number
}

export interface ReclassifyResponse {
  document_id: string
  doc_type: DocType
  current_run: number
  status: DocumentStatus
}

export interface ReviewTaskSummary {
  id: string
  document_id: string
  run_no: number
  round: number
  level: number
  status: 'open' | 'claimed' | 'resolved'
  assigned_to: string | null
  flagged: string[]
  decision: 'approve' | 'reject' | null
  version: number
  created_at: string
  doc_type: string | null
  jurisdiction: string | null
  document_status: DocumentStatus
}

export interface CorrectionItem {
  field_path: string
  old_value: unknown
  new_value: unknown
  reason_code: ReasonCode
  user_id: string
  created_at: string
}

export interface ReviewTaskDetail {
  id: string
  document_id: string
  run_no: number
  round: number
  level: number
  status: 'open' | 'claimed' | 'resolved'
  assigned_to: string | null
  flagged: string[]
  decision: 'approve' | 'reject' | null
  override_reason: string | null
  version: number
  active_seconds: number | null
  created_at: string
  resolved_at: string | null
  document: {
    id: string
    status: DocumentStatus
    doc_type: string | null
    jurisdiction: string | null
    currency: string | null
    current_run: number
    failure_reason: string | null
  }
  fields: ReviewField[]
  data: Record<string, unknown> | null
  issues: RuleIssue[]
  corrections: CorrectionItem[]
}

export interface CorrectionInput {
  field_path: string
  new_value: unknown
  reason_code: ReasonCode
}

export interface DecisionRequest {
  version: number
  decision: 'approve' | 'reject'
  corrections?: CorrectionInput[]
  override_reason?: string | null
  active_seconds?: number | null
}

export interface DecisionResponse {
  task_id: string
  document_id: string
  status: string
  decision: 'approve' | 'reject'
  version: number
  extraction_id: string | null
  issues: RuleIssue[]
}

export interface DeadLetterJobItem {
  job_id: number
  document_id: string
  run_no: number
  kind: string
  attempts: number
  max_attempts: number
  last_error: string | null
  document_status: string
  failure_reason: string | null
  created_at: string
}

export interface FailureReasonCount {
  error: string
  count: number
}

export interface QueueDashboardResponse {
  jobs_by_status: Record<string, number>
  documents_by_status: Record<string, number>
  oldest_queued_age_seconds: number | null
  dead_letter_count: number
  failure_reasons: FailureReasonCount[]
}

export interface DocumentActionResponse {
  document_id: string
  status: string
  run_no: number
  job_id: number
}

export interface EgressBlockedItem {
  document_id: string
  current_run: number
  failure_reason: string | null
  created_at: string
}

export interface EgressBlockedResponse {
  release_allowed: boolean
  endpoint_host: string
  items: EgressBlockedItem[]
}

export interface BatchItem {
  document_id: string
  filename: string
  status: DocumentStatus
  doc_type: string | null
  review_task_id: string | null
  review_task_status: string | null
  review_task_version: number | null
  review_task_claimed_by_other: boolean
  supplier: string | null
  invoice_number: string | null
  date: string | null
  currency: string | null
  total: string | null
  tax_total: string | null
  hard_flag_count: number
  soft_flag_count: number
  not_evaluated_flag_count: number
  lowest_field_confidence: number | null
  is_clean: boolean
  is_duplicate: boolean
  attention_reason?: string | null
  failure_reason: string | null
  issues: RuleIssue[]
  data: Record<string, unknown> | null
}

export interface BatchCounts {
  all: number
  needs_attention: number
  clean: number
  duplicates: number
  failed_blocked: number
  reviewed: number
  by_status: Record<string, number>
}

export interface BatchResponse {
  batch_id: string
  counts: BatchCounts
  total: number
  offset: number
  limit: number
  finalizing_count?: number
  finalize_failed_count?: number
  items: BatchItem[]
}

export interface BulkDecisionItemResult {
  task_id: string
  document_id: string | null
  ok: boolean
  status: string | null
  decision: string | null
  error: string | null
}

export interface BulkDecisionResponse {
  results: BulkDecisionItemResult[]
  succeeded: number
  failed: number
}

export class ApiError extends Error {
  status: number
  detail: string

  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
    this.detail = detail
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  const token = getToken()
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }
  if (init.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const res = await fetch(`${env.apiBaseUrl}${path}`, { ...init, headers })
  if (!res.ok) {
    let detail = res.statusText || 'Request failed'
    try {
      const body = (await res.json()) as { detail?: string }
      if (body.detail) detail = body.detail
    } catch {
      // keep statusText
    }
    throw new ApiError(res.status, detail)
  }
  return (await res.json()) as T
}

export const api = {
  login(username: string, password: string): Promise<LoginResponse> {
    return request<LoginResponse>('/auth/login', {
      method: 'POST',
      body: JSON.stringify({ username, password }),
    })
  },
  registerDocument(body: RegisterDocumentRequest): Promise<RegisterDocumentResponse> {
    return request<RegisterDocumentResponse>('/documents', {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },
  completeDocument(documentId: string): Promise<CompleteDocumentResponse> {
    return request<CompleteDocumentResponse>(`/documents/${documentId}/complete`, {
      method: 'POST',
    })
  },
  getDocument(documentId: string): Promise<DocumentDetailResponse> {
    return request<DocumentDetailResponse>(`/documents/${documentId}`)
  },
  getDocumentPageUrl(documentId: string, page: number): Promise<PageUrlResponse> {
    return request<PageUrlResponse>(`/documents/${documentId}/pages/${page}`)
  },
  reclassifyDocument(documentId: string, docType: DocType): Promise<ReclassifyResponse> {
    return request<ReclassifyResponse>(`/documents/${documentId}/reclassify`, {
      method: 'POST',
      body: JSON.stringify({ doc_type: docType }),
    })
  },
  listReviewTasks(params?: { status?: string; level?: number }): Promise<{ items: ReviewTaskSummary[] }> {
    const qs = new URLSearchParams()
    if (params?.status) qs.set('status', params.status)
    if (params?.level !== undefined) qs.set('level', String(params.level))
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<{ items: ReviewTaskSummary[] }>(`/review-tasks${suffix}`)
  },
  getReviewTask(taskId: string): Promise<ReviewTaskDetail> {
    return request<ReviewTaskDetail>(`/review-tasks/${taskId}`)
  },
  submitDecision(taskId: string, body: DecisionRequest): Promise<DecisionResponse> {
    return request<DecisionResponse>(`/review-tasks/${taskId}/decision`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },
  async downloadApprovedCsv(batchId?: string): Promise<Blob> {
    const headers = new Headers()
    const token = getToken()
    if (token) headers.set('Authorization', `Bearer ${token}`)
    const suffix = batchId ? `?batch_id=${encodeURIComponent(batchId)}` : ''
    const res = await fetch(`${env.apiBaseUrl}/exports/csv${suffix}`, { headers })
    if (!res.ok) {
      throw new ApiError(res.status, res.statusText || 'Export failed')
    }
    return res.blob()
  },
  async downloadApprovedXlsx(batchId?: string): Promise<Blob> {
    const headers = new Headers()
    const token = getToken()
    if (token) headers.set('Authorization', `Bearer ${token}`)
    const suffix = batchId ? `?batch_id=${encodeURIComponent(batchId)}` : ''
    const res = await fetch(`${env.apiBaseUrl}/exports/xlsx${suffix}`, { headers })
    if (!res.ok) {
      throw new ApiError(res.status, res.statusText || 'Export failed')
    }
    return res.blob()
  },
  getQueueDashboard(): Promise<QueueDashboardResponse> {
    return request<QueueDashboardResponse>('/admin/dashboard/queues')
  },
  listDeadLetter(): Promise<DeadLetterJobItem[]> {
    return request<DeadLetterJobItem[]>('/admin/dead-letter')
  },
  retryDocument(documentId: string): Promise<DocumentActionResponse> {
    return request<DocumentActionResponse>(`/admin/documents/${documentId}/retry`, {
      method: 'POST',
    })
  },
  reprocessDocument(documentId: string): Promise<DocumentActionResponse> {
    return request<DocumentActionResponse>(`/admin/documents/${documentId}/reprocess`, {
      method: 'POST',
    })
  },
  getHealth(): Promise<{
    status: string
    demo_fake_model?: boolean
    environment?: string
    bulk_approve_enabled?: boolean
    max_files_per_batch?: number
  }> {
    return request('/healthz')
  },
  getBatch(batchId: string, offset = 0, limit = 100): Promise<BatchResponse> {
    return request<BatchResponse>(`/batches/${batchId}?offset=${offset}&limit=${limit}`)
  },
  bulkDecision(body: {
    task_ids: string[]
    decision: 'approve' | 'reject'
    reason_code?: RejectReasonCode
  }): Promise<BulkDecisionResponse> {
    return request<BulkDecisionResponse>('/review/bulk-decision', {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },
  signup(body: {
    username: string
    email: string
    password: string
    organization_name: string
  }): Promise<{
    access_token: string
    tenant_id: string
    user_id: string
    role: string
    email_verified: boolean
    verification_token?: string | null
  }> {
    return request('/auth/signup', {
      method: 'POST',
      body: JSON.stringify(body),
    })
  },
  logout(): Promise<{ revoked: boolean }> {
    return request<{ revoked: boolean }>('/auth/logout', { method: 'POST' })
  },
  verifyEmail(token: string): Promise<{ verified: boolean }> {
    return request<{ verified: boolean }>('/auth/verify-email', {
      method: 'POST',
      body: JSON.stringify({ token }),
    })
  },
  requestPasswordReset(email: string): Promise<{ requested: boolean; reset_token?: string | null }> {
    return request('/auth/password-reset/request', {
      method: 'POST',
      body: JSON.stringify({ email }),
    })
  },
  confirmPasswordReset(token: string, new_password: string): Promise<{ reset: boolean }> {
    return request<{ reset: boolean }>('/auth/password-reset/confirm', {
      method: 'POST',
      body: JSON.stringify({ token, new_password }),
    })
  },
  unlockDocumentPdf(documentId: string, password: string): Promise<{ document_id: string; status: string }> {
    return request(`/documents/${documentId}/password`, {
      method: 'POST',
      body: JSON.stringify({ password }),
    })
  },
  getEgressBlocked(): Promise<EgressBlockedResponse> {
    return request<EgressBlockedResponse>('/admin/egress-blocked')
  },
  releaseEgressDocument(documentId: string): Promise<DocumentActionResponse> {
    return request<DocumentActionResponse>(`/admin/documents/${documentId}/release-egress`, {
      method: 'POST',
    })
  },
  searchContractClauses(
    query: string,
    top_k = 10,
  ): Promise<{
    query: string
    results: Array<{
      id: string
      document_id: string
      clause_id: string
      category: string
      page: number
      quote: string
      rrf_score: number
      rerank_score?: number
    }>
  }> {
    return request('/contracts/search', {
      method: 'POST',
      body: JSON.stringify({ query, top_k }),
    })
  },
  getContractClauses(documentId: string): Promise<{
    document_id: string
    status: string
    clauses: Array<{ id: string; clause_id: string; category: string; page: number; quote: string }>
    risk_findings: Array<{ rule_id: string; severity: string; clause_id?: string; message: string }>
  }> {
    return request(`/contracts/${documentId}/clauses`)
  },
}
