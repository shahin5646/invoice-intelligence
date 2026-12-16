import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it, vi } from 'vitest'
import { DecisionBar } from '@/components/review/DecisionBar'
import { ApiError, api, type ReviewTaskDetail } from '@/lib/api'
import { ReviewPage } from '@/pages/Review'

describe('DecisionBar', () => {
  it('disables Approve on failing hard rule until an override reason is entered', () => {
    const onApprove = vi.fn()
    const onReject = vi.fn()
    render(
      <DecisionBar hasHardRuleFailure={true} onApprove={onApprove} onReject={onReject} />,
    )

    const approveBtn = screen.getByRole('button', { name: /approve/i })
    expect(approveBtn).toBeDisabled()

    fireEvent.change(screen.getByLabelText(/override reason/i), {
      target: { value: 'Verified rounding against signed copy' },
    })
    expect(approveBtn).not.toBeDisabled()

    fireEvent.click(approveBtn)
    expect(onApprove).toHaveBeenCalledWith('Verified rounding against signed copy')
  })

  it('disables Approve when no data was extracted while keeping Reject enabled', () => {
    const onApprove = vi.fn()
    const onReject = vi.fn()
    render(
      <DecisionBar
        hasHardRuleFailure={true}
        noDataExtracted={true}
        onApprove={onApprove}
        onReject={onReject}
      />,
    )

    expect(screen.getByText(/Cannot approve: no data extracted/i)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /approve/i })).toBeDisabled()
    const rejectBtn = screen.getByRole('button', { name: /reject/i })
    expect(rejectBtn).toBeEnabled()
    fireEvent.click(rejectBtn)
    expect(onReject).toHaveBeenCalledTimes(1)
  })

  it('reloads task on 409 conflict without automatic resubmit', async () => {
    const taskV1: ReviewTaskDetail = {
      id: 'task-409',
      document_id: 'doc-409',
      run_no: 1,
      round: 1,
      level: 1,
      status: 'open',
      assigned_to: null,
      flagged: [],
      decision: null,
      override_reason: null,
      version: 1,
      active_seconds: null,
      created_at: '2026-12-12T10:00:00Z',
      resolved_at: null,
      document: {
        id: 'doc-409',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
      },
      fields: [
        {
          path: 'grand_total',
          value: '1000.00',
          printed: '1000.00',
          currency: 'BDT',
          evidence: [],
          flags: [],
          source: 'model',
        },
      ],
      data: { line_items: [] },
      issues: [],
      corrections: [],
    }
    const taskV2: ReviewTaskDetail = { ...taskV1, version: 2 }

    const getSpy = vi
      .spyOn(api, 'getReviewTask')
      .mockResolvedValueOnce(taskV1)
      .mockResolvedValueOnce(taskV2)
    vi.spyOn(api, 'getDocumentPageUrl').mockResolvedValue({
      document_id: 'doc-409',
      page: 1,
      url: 'http://example.com/p1.png',
      expires_in: 300,
    })
    const submitSpy = vi
      .spyOn(api, 'submitDecision')
      .mockRejectedValueOnce(new ApiError(409, 'Version conflict'))

    render(
      <MemoryRouter initialEntries={['/review/task-409']}>
        <Routes>
          <Route path="/review/:taskId" element={<ReviewPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await waitFor(() => {
      expect(screen.getByText(/Version 1/i)).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /approve/i }))

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent(/reloaded latest version/i)
      expect(screen.getByText(/Version 2/i)).toBeInTheDocument()
    })
    expect(getSpy).toHaveBeenCalledTimes(2)
    expect(submitSpy).toHaveBeenCalledTimes(1)
  })
})
