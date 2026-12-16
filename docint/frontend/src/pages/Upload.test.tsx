import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api } from '@/lib/api'
import { clearToken, getToken, setToken } from '@/lib/auth'
import { LoginPage } from '@/pages/Login'
import { UploadPage } from '@/pages/Upload'

const mockNavigate = vi.fn()

vi.mock('react-router', async () => {
  const actual = await vi.importActual<typeof import('react-router')>('react-router')
  return {
    ...actual,
    useNavigate: () => mockNavigate,
  }
})

describe('Login and Upload', () => {
  beforeEach(() => {
    clearToken()
    vi.restoreAllMocks()
    mockNavigate.mockReset()
    vi.spyOn(crypto.subtle, 'digest').mockResolvedValue(new Uint8Array(32).buffer)
  })

  afterEach(() => {
    vi.useRealTimers()
    cleanup()
  })

  function fakeTimers() {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] })
  }

  async function flushMicrotasks(ticks = 40) {
    for (let i = 0; i < ticks; i++) {
      await Promise.resolve()
    }
  }

  it('signs in and stores bearer token in sessionStorage', async () => {
    vi.spyOn(api, 'login').mockResolvedValue({
      access_token: 'tok-123',
      token_type: 'bearer',
      tenant_id: 't-1',
      role: 'admin',
    })

    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    )

    fireEvent.change(screen.getByLabelText(/username/i), { target: { value: 'admin' } })
    fireEvent.change(screen.getByLabelText(/password/i), { target: { value: 'secret' } })
    fireEvent.click(screen.getByRole('button', { name: /sign in/i }))

    await waitFor(() => {
      expect(api.login).toHaveBeenCalledWith('admin', 'secret')
      expect(getToken()).toBe('tok-123')
    })
  })

  it('registers, uploads to presigned URL, and completes a new file', async () => {
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-1',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-1/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-1/inv.pdf?sig=1',
    })
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-1',
      status: 'QUEUED',
    })

    render(<UploadPage />)
    const file = new File([new Uint8Array([1, 2, 3, 4])], 'inv.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })

    expect(screen.getByText('1 file selected')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await waitFor(() => {
      expect(screen.getByText('QUEUED')).toBeInTheDocument()
    })
    expect(fetchSpy).toHaveBeenCalledWith(
      'http://localhost:8333/docint/t/doc-1/inv.pdf?sig=1',
      expect.objectContaining({ method: 'PUT' }),
    )
    expect(api.completeDocument).toHaveBeenCalledWith('doc-1')
  })

  it('allows removing a staged file before uploading', () => {
    render(<UploadPage />)
    const f1 = new File([new Uint8Array([1, 2])], 'a.pdf', { type: 'application/pdf' })
    const f2 = new File([new Uint8Array([3, 4])], 'b.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [f1, f2] } })

    expect(screen.getByText('2 files selected')).toBeInTheDocument()
    fireEvent.click(screen.getAllByRole('button', { name: /remove/i })[0])
    expect(screen.getByText('1 file selected')).toBeInTheDocument()
    expect(screen.queryByText('a.pdf')).not.toBeInTheDocument()
    expect(screen.getByText('b.pdf')).toBeInTheDocument()
  })

  it('opens the existing document when duplicate is returned', async () => {
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-existing',
      status: 'APPROVED',
      duplicate: true,
      file_key: 't/doc-existing/inv.pdf',
      upload_url: null,
    })
    vi.spyOn(api, 'getDocument').mockResolvedValue({
      document_id: 'doc-existing',
      status: 'APPROVED',
      doc_type: 'invoice',
      jurisdiction: 'BD-VAT',
      currency: 'BDT',
      current_run: 1,
      failure_reason: null,
      extraction: null,
      issues: [],
      audit_summary: [],
    })
    const completeSpy = vi.spyOn(api, 'completeDocument')

    render(<UploadPage />)
    const file = new File([new Uint8Array([9, 8, 7])], 'dup.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await waitFor(() => {
      expect(screen.getByText(/existing document opened/i)).toBeInTheDocument()
      expect(screen.getByText('doc-existing')).toBeInTheDocument()
    })
    expect(completeSpy).not.toHaveBeenCalled()
  })

  it('prompts for PDF password on PASSWORD_REQUIRED, shows error on wrong password, and unlocks without storing password', async () => {
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-pw',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-pw/locked.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-pw/locked.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-pw',
      status: 'PASSWORD_REQUIRED',
    })
    const unlockSpy = vi
      .spyOn(api, 'unlockDocumentPdf')
      .mockRejectedValueOnce(new ApiError(422, 'Incorrect PDF password'))
      .mockResolvedValueOnce({ document_id: 'doc-pw', status: 'QUEUED' })

    render(<UploadPage />)
    const file = new File([new Uint8Array([1, 2, 3])], 'locked.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    const pwdInput = await screen.findByLabelText(/pdf password/i)
    expect(screen.getByText('PASSWORD_REQUIRED')).toBeInTheDocument()

    // First attempt: wrong password -> error shown and input cleared
    fireEvent.change(pwdInput, { target: { value: 'wrong-pass' } })
    fireEvent.click(screen.getByRole('button', { name: /unlock pdf/i }))

    expect(await screen.findByRole('alert')).toHaveTextContent('Incorrect PDF password')
    expect((screen.getByLabelText(/pdf password/i) as HTMLInputElement).value).toBe('')
    expect(screen.getByText('PASSWORD_REQUIRED')).toBeInTheDocument()

    // Second attempt: correct password -> unlocks to QUEUED, no storage of password
    fireEvent.change(screen.getByLabelText(/pdf password/i), { target: { value: 'open-sesame' } })
    fireEvent.click(screen.getByRole('button', { name: /unlock pdf/i }))

    await waitFor(() => {
      expect(unlockSpy).toHaveBeenNthCalledWith(2, 'doc-pw', 'open-sesame')
      expect(screen.getByText('QUEUED')).toBeInTheDocument()
    })
    expect(screen.queryByLabelText(/pdf password/i)).not.toBeInTheDocument()
    expect(sessionStorage.length).toBe(0)
    expect(localStorage.length).toBe(0)
  })

  it('polls QUEUED document with backoff, shows Review now on NEEDS_REVIEW, and stops polling', async () => {
    fakeTimers()
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-poll-1',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-poll-1/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-poll-1/inv.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-poll-1',
      status: 'QUEUED',
    })
    const getDocSpy = vi
      .spyOn(api, 'getDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-poll-1',
        status: 'PROCESSING',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-poll-1',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-poll-1',
        extraction: null,
        issues: [],
        audit_summary: [],
      })
    const listTasksSpy = vi.spyOn(api, 'listReviewTasks')

    render(<UploadPage />)
    const file = new File([new Uint8Array([1, 2, 3])], 'poll.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    expect(screen.getByText('QUEUED')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByText('PROCESSING')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(4000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('button', { name: 'Review now' })).toBeInTheDocument()

    // Polling has stopped
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(2)
    expect(vi.getTimerCount()).toBe(0)

    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Review now' }))
      await flushMicrotasks()
    })
    expect(listTasksSpy).not.toHaveBeenCalled()
    expect(mockNavigate).toHaveBeenCalledWith('/review/task-poll-1')
  })

  it('stops polling after 3 minutes with message and clears timers on unmount', async () => {
    fakeTimers()
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-slow',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-slow/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-slow/inv.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-slow',
      status: 'QUEUED',
    })
    const getDocSpy = vi.spyOn(api, 'getDocument').mockResolvedValue({
      document_id: 'doc-slow',
      status: 'PROCESSING',
      doc_type: null,
      jurisdiction: null,
      currency: null,
      current_run: 1,
      failure_reason: null,
      extraction: null,
      issues: [],
      audit_summary: [],
    })

    const { unmount } = render(<UploadPage />)
    const file = new File([new Uint8Array([4, 5, 6])], 'slow.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    expect(screen.getByText('QUEUED')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(185000)
      await flushMicrotasks()
    })
    expect(screen.getByText('Still processing; check the Review queue')).toBeInTheDocument()
    const callsAtTimeout = getDocSpy.mock.calls.length
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(callsAtTimeout)
    expect(vi.getTimerCount()).toBe(0)

    unmount()
  })

  it('clears active polling timers immediately on unmount', async () => {
    fakeTimers()
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-unmount',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-unmount/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-unmount/inv.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-unmount',
      status: 'QUEUED',
    })
    const getDocSpy = vi.spyOn(api, 'getDocument')

    const { unmount } = render(<UploadPage />)
    const file = new File([new Uint8Array([7, 8])], 'u.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    expect(screen.getByText('QUEUED')).toBeInTheDocument()
    expect(vi.getTimerCount()).toBe(1)
    unmount()
    expect(vi.getTimerCount()).toBe(0)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000)
    })
    expect(getDocSpy).not.toHaveBeenCalled()
  })

  it('shows Review now for duplicate NEEDS_REVIEW and Review all (n) for 2+ ready files', async () => {
    vi.spyOn(api, 'registerDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-1',
        status: 'NEEDS_REVIEW',
        duplicate: true,
        file_key: 't/doc-1/a.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-2',
        status: 'AWAITING_UPLOAD',
        duplicate: false,
        file_key: 't/doc-2/b.pdf',
        upload_url: 'http://localhost:8333/docint/t/doc-2/b.pdf?sig=2',
      })
    vi.spyOn(api, 'getDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-1',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-1',
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-2',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-2',
        extraction: null,
        issues: [],
        audit_summary: [],
      })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-2',
      status: 'NEEDS_REVIEW',
    })

    render(<UploadPage />)
    const f1 = new File([new Uint8Array([1, 2])], 'a.pdf', { type: 'application/pdf' })
    const f2 = new File([new Uint8Array([3, 4])], 'b.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [f1, f2] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await waitFor(() => {
      expect(screen.getAllByRole('button', { name: 'Review now' })).toHaveLength(2)
      expect(screen.getByRole('button', { name: 'Review all (2)' })).toBeInTheDocument()
    })

    fireEvent.click(screen.getByRole('button', { name: 'Review all (2)' }))

    await waitFor(() => {
      expect(mockNavigate).toHaveBeenCalledWith('/review/task-1?batch=1', {
        state: { uploadBatchDocIds: ['doc-2'] },
      })
    })
  })

  it('renders QUARANTINED, EGRESS_BLOCKED, APPROVED, REJECTED without Review now and retries 3x on 5xx before Retry button', async () => {
    fakeTimers()
    vi.spyOn(api, 'registerDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-q',
        status: 'QUARANTINED',
        duplicate: true,
        file_key: 't/doc-q/q.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-e',
        status: 'EGRESS_BLOCKED',
        duplicate: true,
        file_key: 't/doc-e/e.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-a',
        status: 'APPROVED',
        duplicate: true,
        file_key: 't/doc-a/a.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-r',
        status: 'REJECTED',
        duplicate: true,
        file_key: 't/doc-r/r.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-err',
        status: 'QUEUED',
        duplicate: true,
        file_key: 't/doc-err/err.pdf',
        upload_url: null,
      })

    const getDocSpy = vi
      .spyOn(api, 'getDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-q',
        status: 'QUARANTINED',
        doc_type: null,
        jurisdiction: null,
        currency: null,
        current_run: 1,
        failure_reason: 'antivirus:Eicar-Test-Signature',
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-e',
        status: 'EGRESS_BLOCKED',
        doc_type: null,
        jurisdiction: null,
        currency: null,
        current_run: 1,
        failure_reason: 'remote model not approved for real data (Q4)',
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-a',
        status: 'APPROVED',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-r',
        status: 'REJECTED',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-err',
        status: 'QUEUED',
        doc_type: null,
        jurisdiction: null,
        currency: null,
        current_run: 1,
        failure_reason: null,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockRejectedValueOnce(new ApiError(503, 'Upstream unavailable'))
      .mockRejectedValueOnce(new TypeError('Failed to fetch'))
      .mockRejectedValueOnce(new ApiError(502, 'Bad Gateway'))
      .mockRejectedValueOnce(new ApiError(500, 'Internal error'))
      .mockResolvedValueOnce({
        document_id: 'doc-err',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-err',
        extraction: null,
        issues: [],
        audit_summary: [],
      })

    render(<UploadPage />)
    const files = [
      new File([new Uint8Array([1])], 'q.pdf', { type: 'application/pdf' }),
      new File([new Uint8Array([2])], 'e.pdf', { type: 'application/pdf' }),
      new File([new Uint8Array([3])], 'a.pdf', { type: 'application/pdf' }),
      new File([new Uint8Array([4])], 'r.pdf', { type: 'application/pdf' }),
      new File([new Uint8Array([5])], 'err.pdf', { type: 'application/pdf' }),
    ]
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    expect(screen.getByText('antivirus:Eicar-Test-Signature')).toBeInTheDocument()
    expect(screen.getByText('remote model not approved for real data (Q4)')).toBeInTheDocument()
    expect(screen.getByText('APPROVED')).toBeInTheDocument()
    expect(screen.getByText('REJECTED')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Review now' })).not.toBeInTheDocument()

    // Initial poll (2s) + 3 retries (4s, 8s, 10s)
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      await flushMicrotasks()
      await vi.advanceTimersByTimeAsync(4000)
      await flushMicrotasks()
      await vi.advanceTimersByTimeAsync(8000)
      await flushMicrotasks()
      await vi.advanceTimersByTimeAsync(10000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(9)
    expect(screen.getByRole('alert')).toHaveTextContent('Could not check status.')
    const retryBtn = screen.getByRole('button', { name: 'Retry' })
    expect(vi.getTimerCount()).toBe(0)

    await act(async () => {
      fireEvent.click(retryBtn)
      await vi.advanceTimersByTimeAsync(0)
      await flushMicrotasks()
    })
    expect(screen.getByRole('button', { name: 'Review now' })).toBeInTheDocument()
  })

  it('shows Session expired, sign in again on 401 without retrying', async () => {
    fakeTimers()
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-401',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-401/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-401/inv.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-401',
      status: 'QUEUED',
    })
    const getDocSpy = vi
      .spyOn(api, 'getDocument')
      .mockRejectedValue(new ApiError(401, 'Unauthorized'))

    render(<UploadPage />)
    const file = new File([new Uint8Array([1, 2])], '401.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('alert')).toHaveTextContent('Session expired, sign in again')
    expect(vi.getTimerCount()).toBe(0)
  })

  it('shows Being reviewed by someone else when claimed and hides Review now for uploader role', async () => {
    vi.spyOn(api, 'registerDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-claimed',
        status: 'NEEDS_REVIEW',
        duplicate: true,
        file_key: 't/doc-claimed/c.pdf',
        upload_url: null,
      })
      .mockResolvedValueOnce({
        document_id: 'doc-open',
        status: 'NEEDS_REVIEW',
        duplicate: true,
        file_key: 't/doc-open/o.pdf',
        upload_url: null,
      })
    vi.spyOn(api, 'getDocument')
      .mockResolvedValueOnce({
        document_id: 'doc-claimed',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-c',
        review_task_claimed_by_other: true,
        extraction: null,
        issues: [],
        audit_summary: [],
      })
      .mockResolvedValueOnce({
        document_id: 'doc-open',
        status: 'NEEDS_REVIEW',
        doc_type: 'invoice',
        jurisdiction: 'BD-VAT',
        currency: 'BDT',
        current_run: 1,
        failure_reason: null,
        review_task_id: 'task-o',
        review_task_claimed_by_other: false,
        extraction: null,
        issues: [],
        audit_summary: [],
      })

    setToken('tok-uploader', 'uploader')
    render(<UploadPage />)
    const files = [
      new File([new Uint8Array([1])], 'claimed.pdf', { type: 'application/pdf' }),
      new File([new Uint8Array([2])], 'open.pdf', { type: 'application/pdf' }),
    ]
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    expect(await screen.findByText('Being reviewed by someone else')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Review now' })).not.toBeInTheDocument()
  })

  it('enforces max_files_per_batch and supports Retry upload + Review batch', async () => {
    vi.spyOn(api, 'getHealth').mockResolvedValue({
      status: 'ok',
      max_files_per_batch: 2,
    })
    vi.spyOn(api, 'registerDocument')
      .mockRejectedValueOnce(new ApiError(500, 'Register failed'))
      .mockResolvedValue({
        document_id: 'doc-batch-1',
        status: 'AWAITING_UPLOAD',
        duplicate: false,
        file_key: 't/doc-batch-1/a.pdf',
        upload_url: 'http://localhost:8333/docint/t/doc-batch-1/a.pdf?sig=1',
      })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-batch-1',
      status: 'NEEDS_REVIEW',
    })

    render(<UploadPage />)
    await act(async () => {
      await flushMicrotasks()
    })

    const f1 = new File([new Uint8Array([1])], 'a.pdf', { type: 'application/pdf' })
    const f2 = new File([new Uint8Array([2])], 'b.pdf', { type: 'application/pdf' })
    const f3 = new File([new Uint8Array([3])], 'c.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), {
      target: { files: [f1, f2, f3] },
    })

    expect(
      screen.getByText(
        'Only 2 files per batch. 1 were not added; upload them as a second batch.',
      ),
    ).toBeInTheDocument()
    expect(screen.getByText('2 files selected')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    const retryBtn = await screen.findByRole('button', { name: 'Retry upload' })
    fireEvent.click(retryBtn)

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Review batch' })).toBeInTheDocument()
    })
    fireEvent.click(screen.getByRole('button', { name: 'Review batch' }))
    expect(mockNavigate).toHaveBeenCalledWith(expect.stringMatching(/^\/review\?batch=/))
  })

  it('preserves upload entries and polling across navigation inside UploadProvider', async () => {
    fakeTimers()
    const { UploadProvider } = await import('@/context/UploadContext')
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-bg-1',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-bg-1/bg.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-bg-1/bg.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-bg-1',
      status: 'QUEUED',
    })
    const getDocSpy = vi.spyOn(api, 'getDocument').mockResolvedValue({
      document_id: 'doc-bg-1',
      status: 'NEEDS_REVIEW',
      doc_type: 'invoice',
      jurisdiction: 'BD-VAT',
      currency: 'BDT',
      current_run: 1,
      failure_reason: null,
      review_task_id: 'task-bg-1',
      extraction: null,
      issues: [],
      audit_summary: [],
    })

    const view = render(
      <UploadProvider>
        <UploadPage />
      </UploadProvider>,
    )

    const file = new File([new Uint8Array([1, 2])], 'bg.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await act(async () => {
      await flushMicrotasks()
    })
    expect(screen.getByText('QUEUED')).toBeInTheDocument()

    // Simulate navigating away from /upload while UploadProvider stays mounted
    view.rerender(
      <UploadProvider>
        <div>Queue Page</div>
      </UploadProvider>,
    )
    expect(screen.getByText('Queue Page')).toBeInTheDocument()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000)
      await flushMicrotasks()
    })
    expect(getDocSpy).toHaveBeenCalledWith('doc-bg-1')

    // Simulate navigating back to /upload
    view.rerender(
      <UploadProvider>
        <UploadPage />
      </UploadProvider>,
    )
    expect(screen.getByRole('button', { name: 'Review now' })).toBeInTheDocument()
  })

  it('attaches beforeunload warning while uploads are in flight and removes it when finished', async () => {
    let resolveRegister!: (val: {
      document_id: string
      status: 'AWAITING_UPLOAD'
      duplicate: boolean
      file_key: string
      upload_url: string
    }) => void
    const registerSpy = vi.spyOn(api, 'registerDocument').mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveRegister = resolve
        }),
    )
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-unload',
      status: 'NEEDS_REVIEW',
    })

    render(<UploadPage />)
    const file = new File([new Uint8Array([1, 2])], 'unload.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await waitFor(() => {
      expect(registerSpy).toHaveBeenCalledTimes(1)
    })

    const duringEvent = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(duringEvent)
    expect(duringEvent.defaultPrevented).toBe(true)

    resolveRegister({
      document_id: 'doc-unload',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-unload/unload.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-unload/unload.pdf?sig=1',
    })

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Review now' })).toBeInTheDocument()
    })

    const afterEvent = new Event('beforeunload', { cancelable: true })
    window.dispatchEvent(afterEvent)
    expect(afterEvent.defaultPrevented).toBe(false)
  })

  it('refreshes NEEDS_REVIEW entries to APPROVED when returning to UploadPage', async () => {
    const { UploadProvider } = await import('@/context/UploadContext')
    vi.spyOn(api, 'registerDocument').mockResolvedValue({
      document_id: 'doc-refresh-1',
      status: 'AWAITING_UPLOAD',
      duplicate: false,
      file_key: 't/doc-refresh-1/inv.pdf',
      upload_url: 'http://localhost:8333/docint/t/doc-refresh-1/inv.pdf?sig=1',
    })
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response(null, { status: 200 }))
    vi.spyOn(api, 'completeDocument').mockResolvedValue({
      document_id: 'doc-refresh-1',
      status: 'NEEDS_REVIEW',
    })
    const getDocSpy = vi.spyOn(api, 'getDocument').mockResolvedValue({
      document_id: 'doc-refresh-1',
      status: 'APPROVED',
      doc_type: 'invoice',
      jurisdiction: 'BD-VAT',
      currency: 'BDT',
      current_run: 1,
      failure_reason: null,
      review_task_id: null,
      review_task_claimed_by_other: false,
      extraction: null,
      issues: [],
      audit_summary: [],
    })

    const view = render(
      <UploadProvider>
        <UploadPage />
      </UploadProvider>,
    )
    const file = new File([new Uint8Array([1, 2])], 'inv.pdf', { type: 'application/pdf' })
    fireEvent.change(screen.getByLabelText(/choose files to upload/i), { target: { files: [file] } })
    fireEvent.click(screen.getByRole('button', { name: /^upload$/i }))

    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Review now' })).toBeInTheDocument()
    })

    // Simulate navigating away and returning to /upload after approving in review
    view.rerender(
      <UploadProvider>
        <div>Reviewing elsewhere</div>
      </UploadProvider>,
    )
    view.rerender(
      <UploadProvider>
        <UploadPage />
      </UploadProvider>,
    )

    await waitFor(() => {
      expect(getDocSpy).toHaveBeenCalledWith('doc-refresh-1')
      expect(screen.getByText('APPROVED')).toBeInTheDocument()
    })
    expect(screen.queryByRole('button', { name: 'Review now' })).not.toBeInTheDocument()
  })
})
