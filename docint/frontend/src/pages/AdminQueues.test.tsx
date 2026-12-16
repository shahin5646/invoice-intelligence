import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/lib/api'
import { AdminQueuesPage } from '@/pages/AdminQueues'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('AdminQueuesPage', () => {
  it('renders queue metrics and retries a dead-letter job', async () => {
    const dashSpy = vi.spyOn(api, 'getQueueDashboard').mockResolvedValue({
      jobs_by_status: { queued: 2, running: 1, done: 10, dead: 1 },
      documents_by_status: { QUARANTINED: 1 },
      oldest_queued_age_seconds: 12,
      dead_letter_count: 1,
      failure_reasons: [{ error: 'TimeoutError', count: 1 }],
    })
    vi.spyOn(api, 'listDeadLetter').mockResolvedValue([
      {
        job_id: 99,
        document_id: 'doc-dead-1',
        run_no: 1,
        kind: 'process',
        attempts: 3,
        max_attempts: 3,
        last_error: 'TimeoutError',
        document_status: 'QUARANTINED',
        failure_reason: 'TimeoutError',
        created_at: '2026-12-12T10:00:00Z',
      },
    ])
    vi.spyOn(api, 'getEgressBlocked').mockResolvedValue({
      release_allowed: false,
      endpoint_host: 'api.inmetech.com',
      items: [],
    })
    const retrySpy = vi.spyOn(api, 'retryDocument').mockResolvedValue({
      document_id: 'doc-dead-1',
      status: 'QUEUED',
      run_no: 1,
      job_id: 99,
    })

    render(<AdminQueuesPage />)

    await waitFor(() => {
      expect(screen.getByText('doc-dead-1')).toBeTruthy()
    })
    expect(dashSpy).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(retrySpy).toHaveBeenCalledWith('doc-dead-1')
    })
  })

  it('hides Release button when config blocks endpoint and shows it when allowed', async () => {
    vi.spyOn(api, 'getQueueDashboard').mockResolvedValue({
      jobs_by_status: { queued: 0, running: 0, done: 0, dead: 0 },
      documents_by_status: { EGRESS_BLOCKED: 1 },
      oldest_queued_age_seconds: null,
      dead_letter_count: 0,
      failure_reasons: [],
    })
    vi.spyOn(api, 'listDeadLetter').mockResolvedValue([])
    const egressSpy = vi
      .spyOn(api, 'getEgressBlocked')
      .mockResolvedValueOnce({
        release_allowed: false,
        endpoint_host: 'api.inmetech.com',
        items: [
          {
            document_id: 'doc-egress-1',
            current_run: 1,
            failure_reason: 'remote model not approved for real data (Q4)',
            created_at: '2026-12-15T00:00:00Z',
          },
        ],
      })
      .mockResolvedValueOnce({
        release_allowed: true,
        endpoint_host: 'api.inmetech.com',
        items: [
          {
            document_id: 'doc-egress-1',
            current_run: 1,
            failure_reason: 'remote model not approved for real data (Q4)',
            created_at: '2026-12-15T00:00:00Z',
          },
        ],
      })
      .mockResolvedValueOnce({
        release_allowed: true,
        endpoint_host: 'api.inmetech.com',
        items: [],
      })
    const releaseSpy = vi.spyOn(api, 'releaseEgressDocument').mockResolvedValue({
      document_id: 'doc-egress-1',
      status: 'QUEUED',
      run_no: 2,
      job_id: 101,
    })

    render(<AdminQueuesPage />)

    expect(await screen.findByText('doc-egress-1')).toBeTruthy()
    expect(screen.getByText(/ALLOW_REMOTE_LLM_ON_REAL_DATA=true/i)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Release' })).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))

    const releaseBtn = await screen.findByRole('button', { name: 'Release' })
    fireEvent.click(releaseBtn)

    await waitFor(() => {
      expect(egressSpy).toHaveBeenCalledTimes(3)
      expect(releaseSpy).toHaveBeenCalledWith('doc-egress-1')
    })
  })
})
