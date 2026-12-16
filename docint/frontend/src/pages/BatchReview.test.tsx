import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, type BatchResponse } from '@/lib/api'
import { clearToken } from '@/lib/auth'
import { BatchReviewPage } from '@/pages/BatchReview'

const mockNavigate = vi.fn()

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router')
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  }
})

function makeBatch(overrides: Partial<BatchResponse> = {}): BatchResponse {
  return {
    batch_id: 'batch-1',
    counts: {
      all: 3,
      needs_attention: 1,
      clean: 1,
      duplicates: 1,
      failed_blocked: 1,
      reviewed: 0,
      by_status: { NEEDS_REVIEW: 2, EGRESS_BLOCKED: 1 },
    },
    total: 3,
    offset: 0,
    limit: 100,
    items: [
      {
        document_id: 'doc-dup',
        filename: 'dup.pdf',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        review_task_id: 'task-dup',
        review_task_status: 'open',
        review_task_version: 1,
        review_task_claimed_by_other: false,
        supplier: 'Alpha Ltd',
        invoice_number: 'INV-DUP',
        date: '2026-12-01',
        currency: 'BDT',
        total: '500.00',
        tax_total: '75.00',
        hard_flag_count: 1,
        soft_flag_count: 0,
        not_evaluated_flag_count: 0,
        lowest_field_confidence: 0.91,
        is_clean: false,
        is_duplicate: true,
        attention_reason: 'duplicate invoice (V14)',
        failure_reason: null,
        issues: [{ rule_id: 'V14', severity: 'hard', fields: ['invoice_number'], message: 'Duplicate' }],
        data: null,
      },
      {
        document_id: 'doc-clean',
        filename: 'clean.pdf',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        review_task_id: 'task-clean',
        review_task_status: 'open',
        review_task_version: 1,
        review_task_claimed_by_other: false,
        supplier: 'Beta Ltd',
        invoice_number: 'INV-CLEAN',
        date: '2026-12-02',
        currency: 'BDT',
        total: '1150.00',
        tax_total: '150.00',
        hard_flag_count: 0,
        soft_flag_count: 0,
        not_evaluated_flag_count: 0,
        lowest_field_confidence: 0.98,
        is_clean: true,
        is_duplicate: false,
        failure_reason: null,
        issues: [],
        data: null,
      },
      {
        document_id: 'doc-blocked',
        filename: 'blocked.pdf',
        status: 'EGRESS_BLOCKED',
        doc_type: null,
        review_task_id: null,
        review_task_status: null,
        review_task_version: null,
        review_task_claimed_by_other: false,
        supplier: null,
        invoice_number: null,
        date: null,
        currency: null,
        total: null,
        tax_total: null,
        hard_flag_count: 0,
        soft_flag_count: 0,
        not_evaluated_flag_count: 0,
        lowest_field_confidence: null,
        is_clean: false,
        is_duplicate: false,
        failure_reason: 'remote model not approved for real data (Q4)',
        issues: [],
        data: null,
      },
    ],
    ...overrides,
  }
}

describe('BatchReviewPage', () => {
  beforeEach(() => {
    clearToken()
    vi.restoreAllMocks()
    mockNavigate.mockReset()
  })

  afterEach(() => {
    vi.useRealTimers()
    cleanup()
  })

  it('filters rows, selects clean rows, confirms bulk approve with currency totals, and supports bulk reject reason', async () => {
    vi.spyOn(api, 'getHealth').mockResolvedValue({
      status: 'ok',
      bulk_approve_enabled: true,
      max_files_per_batch: 50,
    })
    vi.spyOn(api, 'getBatch').mockResolvedValue(makeBatch())
    const bulkSpy = vi.spyOn(api, 'bulkDecision').mockResolvedValue({
      results: [{ task_id: 'task-clean', document_id: 'doc-clean', ok: true, status: 'resolved', decision: 'approve', error: null }],
      succeeded: 1,
      failed: 0,
    })

    render(
      <MemoryRouter initialEntries={['/review?batch=batch-1']}>
        <Routes>
          <Route path="/review" element={<BatchReviewPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('dup.pdf')).toBeInTheDocument()
    expect(screen.getByText('duplicate invoice (V14)')).toBeInTheDocument()
    expect(screen.getByText(/0 of 3 reviewed/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Export approved from this batch (CSV)' })).toBeEnabled()

    // Filter to Clean
    fireEvent.click(screen.getByRole('button', { name: 'Clean (1)' }))
    expect(screen.getByText('clean.pdf')).toBeInTheDocument()
    expect(screen.queryByText('dup.pdf')).not.toBeInTheDocument()

    // Back to All and Select all clean (never pre-selected)
    fireEvent.click(screen.getByRole('button', { name: 'All (3)' }))
    expect(screen.queryByRole('button', { name: /Approve selected/i })).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Select all clean' }))

    const approveSelBtn = screen.getByRole('button', { name: 'Approve selected (1)' })
    fireEvent.click(approveSelBtn)
    expect(screen.getByRole('dialog', { name: 'Confirm bulk approve' })).toBeInTheDocument()
    expect(screen.getByText('BDT: 1150.00')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Confirm Approve' }))
    await waitFor(() => {
      expect(bulkSpy).toHaveBeenCalledWith({
        task_ids: ['task-clean'],
        decision: 'approve',
        reason_code: undefined,
      })
    })

    // Bulk reject with reason code
    fireEvent.click(screen.getByLabelText('Select dup.pdf'))
    fireEvent.click(screen.getByRole('button', { name: 'Reject selected (1)' }))
    fireEvent.change(screen.getByRole('combobox', { name: 'Reject reason' }), { target: { value: 'duplicate' } })
    fireEvent.click(screen.getByRole('button', { name: 'Confirm Reject' }))
    await waitFor(() => {
      expect(bulkSpy).toHaveBeenCalledWith({
        task_ids: ['task-dup'],
        decision: 'reject',
        reason_code: 'duplicate',
      })
    })
  })

  it('hides Approve selected when bulk_approve_enabled is false and supports keyboard shortcuts', async () => {
    vi.spyOn(api, 'getHealth').mockResolvedValue({
      status: 'ok',
      bulk_approve_enabled: false,
      max_files_per_batch: 50,
    })
    vi.spyOn(api, 'getBatch').mockResolvedValue(makeBatch())
    const bulkSpy = vi.spyOn(api, 'bulkDecision').mockResolvedValue({
      results: [{ task_id: 'task-clean', document_id: 'doc-clean', ok: true, status: 'resolved', decision: 'approve', error: null }],
      succeeded: 1,
      failed: 0,
    })

    render(
      <MemoryRouter initialEntries={['/review?batch=batch-1']}>
        <Routes>
          <Route path="/review" element={<BatchReviewPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('clean.pdf')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Select all clean' }))
    expect(screen.queryByRole('button', { name: /Approve selected/i })).not.toBeInTheDocument()

    // J moves to clean.pdf (row 2), A approves clean row
    fireEvent.keyDown(window, { key: 'j' })
    fireEvent.keyDown(window, { key: 'a' })
    await waitFor(() => {
      expect(bulkSpy).toHaveBeenCalledWith({
        task_ids: ['task-clean'],
        decision: 'approve',
        reason_code: undefined,
      })
    })

    // Enter on row 1 (dup.pdf) opens detail view
    fireEvent.keyDown(window, { key: 'k' })
    fireEvent.keyDown(window, { key: 'Enter' })
    expect(mockNavigate).toHaveBeenCalledWith('/review/task-dup?batch=batch-1')
  })

  it('polls batch until no processing rows remain and stops timers on unmount', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
    vi.spyOn(api, 'getHealth').mockResolvedValue({
      status: 'ok',
      bulk_approve_enabled: false,
      max_files_per_batch: 50,
    })
    const processingBatch = makeBatch({
      items: [
        {
          ...makeBatch().items[1],
          document_id: 'doc-proc',
          filename: 'proc.pdf',
          status: 'PROCESSING',
          review_task_id: null,
          is_clean: false,
        },
      ],
    })
    const readyBatch = makeBatch({
      items: [makeBatch().items[1]],
    })
    const getBatchSpy = vi
      .spyOn(api, 'getBatch')
      .mockResolvedValueOnce(processingBatch)
      .mockResolvedValueOnce(readyBatch)

    const { unmount } = render(
      <MemoryRouter initialEntries={['/review?batch=batch-1']}>
        <Routes>
          <Route path="/review" element={<BatchReviewPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await act(async () => {
      for (let i = 0; i < 10; i++) await Promise.resolve()
    })
    expect(getBatchSpy).toHaveBeenCalledTimes(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      for (let i = 0; i < 10; i++) await Promise.resolve()
    })
    expect(getBatchSpy).toHaveBeenCalledTimes(2)
    expect(vi.getTimerCount()).toBe(0)
    unmount()
  })

  it('disables export buttons and shows finalizing count while finalizing_count > 0', async () => {
    vi.spyOn(api, 'getHealth').mockResolvedValue({
      status: 'ok',
      bulk_approve_enabled: false,
      max_files_per_batch: 50,
    })
    vi.spyOn(api, 'getBatch').mockResolvedValue({
      ...makeBatch(),
      finalizing_count: 2,
      finalize_failed_count: 1,
    })

    render(
      <MemoryRouter initialEntries={['/review?batch=batch-1']}>
        <Routes>
          <Route path="/review" element={<BatchReviewPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(await screen.findByText('2 documents finalizing')).toBeInTheDocument()
    expect(screen.getByText(/1 failed to finalize, see/i)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Queues' })).toHaveAttribute('href', '/admin/queues')
    expect(screen.getByRole('button', { name: 'Export approved from this batch (CSV)' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Export approved from this batch (XLSX)' })).toBeDisabled()
  })
})
