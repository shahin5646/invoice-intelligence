import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ReviewPage } from '@/pages/Review'
import { ApiError, api, type ReviewTaskDetail } from '@/lib/api'

const mockNavigate = vi.fn()

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router')
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  }
})

function makeNonInvoiceTask(): ReviewTaskDetail {
  return {
    id: 'task-1',
    document_id: 'doc-non-inv-1',
    run_no: 1,
    round: 1,
    level: 1,
    status: 'open',
    assigned_to: null,
    flagged: [],
    decision: null,
    override_reason: null,
    version: 1,
    active_seconds: 0,
    created_at: '2026-12-15T00:00:00Z',
    resolved_at: null,
    document: {
      id: 'doc-non-inv-1',
      status: 'NEEDS_REVIEW',
      doc_type: 'non_invoice',
      jurisdiction: 'GENERIC',
      currency: null,
      current_run: 1,
      failure_reason: null,
    },
    fields: [],
    data: null,
    issues: [],
    corrections: [],
  }
}

describe('ReviewPage non-invoice handling', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    mockNavigate.mockReset()
  })

  it('shows non-invoice actions and reclassifies as invoice on click', async () => {
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(makeNonInvoiceTask())
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-non-inv-1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })
    const reclassifySpy = vi.spyOn(api, 'reclassifyDocument').mockResolvedValue({
      document_id: 'doc-non-inv-1',
      doc_type: 'invoice',
      current_run: 2,
      status: 'QUEUED',
    })

    render(
      <MemoryRouter initialEntries={['/review/task-1']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    expect(await screen.findByText(/classified as not an invoice/i)).toBeInTheDocument()
    const rejectBtn = screen.getByRole('button', { name: 'Reject' })
    const reclassifyBtn = screen.getByRole('button', { name: 'Treat as invoice and extract' })
    expect(rejectBtn).toBeInTheDocument()
    expect(reclassifyBtn).toBeInTheDocument()

    fireEvent.click(reclassifyBtn)

    await waitFor(() => {
      expect(reclassifySpy).toHaveBeenCalledWith('doc-non-inv-1', 'invoice')
      expect(mockNavigate).toHaveBeenCalledWith('/queue', { replace: true })
    })
  })

  it('submits reject decision from non-invoice card', async () => {
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(makeNonInvoiceTask())
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-non-inv-1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })
    const decisionSpy = vi.spyOn(api, 'submitDecision').mockResolvedValue({
      task_id: 'task-1',
      document_id: 'doc-non-inv-1',
      decision: 'reject',
      version: 2,
      status: 'resolved',
      extraction_id: null,
      issues: [],
    })

    render(
      <MemoryRouter initialEntries={['/review/task-1']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    const rejectBtn = await screen.findByRole('button', { name: 'Reject' })
    fireEvent.click(rejectBtn)

    await waitFor(() => {
      expect(decisionSpy).toHaveBeenCalledWith(
        'task-1',
        expect.objectContaining({ decision: 'reject', version: 1 })
      )
      expect(mockNavigate).toHaveBeenCalledWith('/queue', { replace: true })
    })
  })

  it('shows Next document from this upload after batch approve and returns to /upload when none left', async () => {
    const invoiceTask: ReviewTaskDetail = {
      ...makeNonInvoiceTask(),
      id: 'task-b1',
      document_id: 'doc-b1',
      document: {
        ...makeNonInvoiceTask().document,
        id: 'doc-b1',
        doc_type: 'invoice',
      },
      fields: [
        {
          path: 'invoice_number',
          value: 'INV-1',
          printed: 'INV-1',
          currency: null,
          evidence: [],
          flags: [],
          source: 'model',
        },
      ],
    }
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(invoiceTask)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-b1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })
    vi.spyOn(api, 'submitDecision').mockResolvedValue({
      task_id: 'task-b1',
      document_id: 'doc-b1',
      decision: 'approve',
      version: 2,
      status: 'resolved',
      extraction_id: null,
      issues: [],
    })
    vi.spyOn(api, 'getDocument').mockResolvedValue({
      document_id: 'doc-b2',
      status: 'NEEDS_REVIEW',
      doc_type: 'invoice',
      jurisdiction: 'BD-VAT',
      currency: 'BDT',
      current_run: 1,
      failure_reason: null,
      review_task_id: 'task-b2',
      extraction: null,
      issues: [],
      audit_summary: [],
    })

    render(
      <MemoryRouter
        initialEntries={[{ pathname: '/review/task-b1', search: '?batch=1', state: { uploadBatchDocIds: ['doc-b2'] } }]}
      >
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    const approveBtn = await screen.findByRole('button', { name: /approve/i })
    fireEvent.click(approveBtn)

    expect(await screen.findByText('Document approved.')).toBeInTheDocument()
    const nextBtn = screen.getByRole('button', { name: 'Next document from this upload' })
    expect(mockNavigate).not.toHaveBeenCalled()

    fireEvent.click(nextBtn)
    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/review/task-b2?batch=1', {
        state: { uploadBatchDocIds: [] },
      })
    })
  })

  it('returns to /upload after approving the last document in an upload batch', async () => {
    const lastTask: ReviewTaskDetail = {
      ...makeNonInvoiceTask(),
      id: 'task-b2',
      document_id: 'doc-b2',
      document: {
        ...makeNonInvoiceTask().document,
        id: 'doc-b2',
        doc_type: 'invoice',
      },
      fields: [],
    }
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(lastTask)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-b2',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })
    vi.spyOn(api, 'submitDecision').mockResolvedValue({
      task_id: 'task-b2',
      document_id: 'doc-b2',
      decision: 'approve',
      version: 2,
      status: 'resolved',
      extraction_id: null,
      issues: [],
    })

    render(
      <MemoryRouter
        initialEntries={[{ pathname: '/review/task-b2', state: { uploadBatchDocIds: [] } }]}
      >
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    const approveBtn = await screen.findByRole('button', { name: /approve/i })
    fireEvent.click(approveBtn)

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/upload', { replace: true })
    })
  })

  it('redirects to /upload when batch route is refreshed without uploadBatchDocIds state', async () => {
    const getTaskSpy = vi.spyOn(api, 'getReviewTask')
    render(
      <MemoryRouter initialEntries={['/review/task-b1?batch=1']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
          <Route path="/upload" element={<div>Upload Home</div>} />
        </Routes>
      </MemoryRouter>
    )

    expect(await screen.findByText('Upload Home')).toBeInTheDocument()
    expect(getTaskSpy).not.toHaveBeenCalled()
  })

  it('skips non-NEEDS_REVIEW and 404 documents when advancing upload batch', async () => {
    const firstTask: ReviewTaskDetail = {
      ...makeNonInvoiceTask(),
      id: 'task-s1',
      document_id: 'doc-s1',
      document: { ...makeNonInvoiceTask().document, id: 'doc-s1', doc_type: 'invoice' },
      fields: [],
    }
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(firstTask)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-s1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })
    vi.spyOn(api, 'submitDecision').mockResolvedValue({
      task_id: 'task-s1',
      document_id: 'doc-s1',
      decision: 'approve',
      version: 2,
      status: 'resolved',
      extraction_id: null,
      issues: [],
    })
    vi.spyOn(api, 'getDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-approved',
        status: 'APPROVED',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: null,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockRejectedValueOnce(new ApiError(404, 'Document not found'))
      .mockResolvedValueOnce({
        document_id: 'doc-ready',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-ready',
        extraction: null,
        issues: [],
        audit_summary: [],
      })

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: '/review/task-s1',
            search: '?batch=1',
            state: { uploadBatchDocIds: ['doc-approved', 'doc-missing', 'doc-ready'] },
          },
        ]}
      >
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    fireEvent.click(await screen.findByRole('button', { name: /approve/i }))
    const nextBtn = await screen.findByRole('button', { name: 'Next document from this upload' })
    fireEvent.click(nextBtn)

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/review/task-ready?batch=1', {
        state: { uploadBatchDocIds: [] },
      })
    })
  })

  it('shows clear permission error when an uploader without reviewer role opens review', async () => {
    vi.spyOn(api, 'getReviewTask').mockRejectedValue(new ApiError(403, 'Insufficient role'))

    render(
      <MemoryRouter initialEntries={['/review/task-1']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    expect(
      await screen.findByText('You do not have the reviewer role required to review this document.')
    ).toBeInTheDocument()
  })

  it('renders read-only view and hides decision buttons when task is already resolved', async () => {
    const resolvedTask: ReviewTaskDetail = {
      ...makeNonInvoiceTask(),
      id: 'task-resolved',
      status: 'resolved',
      decision: 'approve',
      document: {
        ...makeNonInvoiceTask().document,
        status: 'APPROVED',
        doc_type: 'invoice',
      },
      fields: [
        {
          path: 'invoice_number',
          value: 'INV-100',
          printed: 'INV-100',
          currency: null,
          source: 'llm',
          flags: [],
          evidence: [],
        },
      ],
    }
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(resolvedTask)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })

    render(
      <MemoryRouter initialEntries={['/review/task-resolved']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    expect(await screen.findByText(/already/i)).toHaveTextContent(/APPROVED.*read-only/i)
    expect(screen.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /reject/i })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^edit$/i })).not.toBeInTheDocument()
  })

  it('locks resolved task even when document status is still NEEDS_REVIEW', async () => {
    const level1ResolvedTask: ReviewTaskDetail = {
      ...makeNonInvoiceTask(),
      id: 'task-l1-resolved',
      status: 'resolved',
      decision: 'approve',
      document: {
        ...makeNonInvoiceTask().document,
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
      },
      fields: [],
    }
    vi.spyOn(api, 'getReviewTask').mockResolvedValue(level1ResolvedTask)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-1',
      page: 1,
      url: 'http://example.test/page1.png',
      expires_in: 300,
    })

    render(
      <MemoryRouter initialEntries={['/review/task-l1-resolved']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>
    )

    expect(await screen.findByText(/already resolved/i)).toHaveTextContent(/NEEDS_REVIEW.*read-only/i)
    expect(screen.queryByRole('button', { name: /approve/i })).not.toBeInTheDocument()
  })
})
