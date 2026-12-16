import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, type ReviewTaskSummary } from '@/lib/api'
import { QueuePage } from '@/pages/Queue'

function makeTask(overrides: Partial<ReviewTaskSummary> = {}): ReviewTaskSummary {
  return {
    id: 'task-1',
    document_id: 'doc-1',
    run_no: 1,
    round: 1,
    level: 1,
    status: 'open',
    assigned_to: null,
    flagged: ['V09'],
    decision: null,
    version: 1,
    created_at: '2026-12-12T10:00:00Z',
    doc_type: 'invoice',
    jurisdiction: 'BD-VAT',
    document_status: 'NEEDS_REVIEW',
    ...overrides,
  }
}

describe('QueuePage', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
  })

  it('renders distinct loading state before tasks arrive', () => {
    vi.spyOn(api, 'listReviewTasks').mockReturnValue(new Promise(() => {}))
    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    expect(screen.getByTestId('queue-loading')).toBeInTheDocument()
    expect(screen.queryByTestId('queue-empty')).not.toBeInTheDocument()
    expect(screen.queryByTestId('queue-error')).not.toBeInTheDocument()
  })

  it('renders distinct empty queue state when zero tasks return', async () => {
    vi.spyOn(api, 'listReviewTasks').mockResolvedValue({ items: [] })
    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByTestId('queue-empty')).toBeInTheDocument()
    })
    expect(screen.queryByTestId('queue-loading')).not.toBeInTheDocument()
    expect(screen.queryByTestId('queue-quarantined')).not.toBeInTheDocument()
  })

  it('renders distinct quarantined banner and row badge when a task is quarantined', async () => {
    vi.spyOn(api, 'listReviewTasks').mockResolvedValue({
      items: [makeTask({ document_status: 'QUARANTINED' })],
    })
    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByTestId('queue-quarantined')).toBeInTheDocument()
      expect(screen.getByText('QUARANTINED')).toBeInTheDocument()
    })
  })

  it('renders distinct error state with retry when request fails', async () => {
    vi.spyOn(api, 'listReviewTasks').mockRejectedValue(new ApiError(500, 'Database unavailable'))
    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByTestId('queue-error')).toBeInTheDocument()
      expect(screen.getByText(/Database unavailable/i)).toBeInTheDocument()
    })
    expect(screen.getByRole('button', { name: /retry/i })).toBeInTheDocument()
  })

  it('triggers CSV and Excel approved exports from QueuePage', async () => {
    vi.spyOn(api, 'listReviewTasks').mockResolvedValue({ items: [] })
    const csvSpy = vi.spyOn(api, 'downloadApprovedCsv').mockResolvedValue(new Blob(['a,b']))
    const xlsxSpy = vi.spyOn(api, 'downloadApprovedXlsx').mockResolvedValue(new Blob(['pk']))
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:test')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})

    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    await waitFor(() => {
      expect(screen.getByTestId('queue-empty')).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: /export csv/i }))
    fireEvent.click(screen.getByRole('button', { name: /export excel/i }))

    await waitFor(() => {
      expect(csvSpy).toHaveBeenCalledTimes(1)
      expect(xlsxSpy).toHaveBeenCalledTimes(1)
    })
  })

  it('renders View (resolved) link for resolved tasks', async () => {
    vi.spyOn(api, 'listReviewTasks').mockResolvedValue({
      items: [makeTask({ status: 'resolved', document_status: 'APPROVED' })],
    })
    render(
      <MemoryRouter>
        <QueuePage />
      </MemoryRouter>,
    )
    expect(await screen.findByRole('link', { name: 'View (resolved)' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Open review' })).not.toBeInTheDocument()
  })
})
