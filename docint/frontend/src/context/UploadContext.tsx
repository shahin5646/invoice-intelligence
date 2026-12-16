import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router'
import type { UploadEntry } from '@/components/upload/UploadList'
import { UploadContext } from '@/context/useUpload'
import { ApiError, api, type DocumentDetailResponse } from '@/lib/api'
import { canReview } from '@/lib/auth'

const INITIAL_POLL_MS = 2000
const MAX_POLL_MS = 10000
const POLL_TIMEOUT_MS = 180000
const MAX_ERROR_RETRIES = 3
const MAX_PARALLEL_UPLOADS = 3
const DEFAULT_MAX_FILES_PER_BATCH = 50

async function sha256Hex(file: File): Promise<string> {
  const buf = await file.arrayBuffer()
  const hash = await crypto.subtle.digest('SHA-256', buf)
  return Array.from(new Uint8Array(hash))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

function isPollableStatus(status: string): boolean {
  return status === 'QUEUED' || status === 'PROCESSING'
}

export function UploadProvider({ children }: { children: ReactNode }) {
  const navigate = useNavigate()
  const [stagedFiles, setStagedFiles] = useState<File[]>([])
  const [entries, setEntries] = useState<UploadEntry[]>([])
  const [selectedDoc, setSelectedDoc] = useState<DocumentDetailResponse | null>(null)
  const [busy, setBusy] = useState(false)
  const [reviewError, setReviewError] = useState<string | null>(null)
  const [batchLimitMessage, setBatchLimitMessage] = useState<string | null>(null)
  const [maxFilesPerBatch, setMaxFilesPerBatch] = useState<number>(DEFAULT_MAX_FILES_PER_BATCH)
  const [activeBatchId, setActiveBatchId] = useState<string | null>(null)
  const timersRef = useRef<Map<string, ReturnType<typeof setTimeout>>>(new Map())
  const mountedRef = useRef(true)
  const entriesRef = useRef<UploadEntry[]>(entries)

  useEffect(() => {
    entriesRef.current = entries
  }, [entries])

  useEffect(() => {
    mountedRef.current = true
    const timers = timersRef.current
    void api
      .getHealth()
      .then((h) => {
        if (mountedRef.current && typeof h.max_files_per_batch === 'number' && h.max_files_per_batch > 0) {
          setMaxFilesPerBatch(h.max_files_per_batch)
        }
      })
      .catch(() => {})
    return () => {
      mountedRef.current = false
      for (const timer of timers.values()) {
        clearTimeout(timer)
      }
      timers.clear()
    }
  }, [])

  useEffect(() => {
    if (!busy) return
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault()
      event.returnValue = ''
    }
    window.addEventListener('beforeunload', handleBeforeUnload)
    return () => {
      window.removeEventListener('beforeunload', handleBeforeUnload)
    }
  }, [busy])

  function updateEntry(localId: string, patch: Partial<UploadEntry>) {
    setEntries((prev) => prev.map((item) => (item.localId === localId ? { ...item, ...patch } : item)))
  }

  function stopPolling(localId: string) {
    const existing = timersRef.current.get(localId)
    if (existing !== undefined) {
      clearTimeout(existing)
      timersRef.current.delete(localId)
    }
  }

  function startPolling(localId: string, documentId: string, immediate = false) {
    stopPolling(localId)
    const startedAt = Date.now()
    let errorRetries = 0

    const schedule = (delayMs: number, nextBackoffMs = delayMs) => {
      if (!mountedRef.current) return
      const timer = setTimeout(() => {
        timersRef.current.delete(localId)
        void poll(nextBackoffMs)
      }, delayMs)
      timersRef.current.set(localId, timer)
    }

    const poll = async (currentDelayMs: number) => {
      if (!mountedRef.current) return
      if (Date.now() - startedAt >= POLL_TIMEOUT_MS) {
        updateEntry(localId, { pollTimedOut: true })
        return
      }
      try {
        const doc = await api.getDocument(documentId)
        if (!mountedRef.current) return
        errorRetries = 0
        updateEntry(localId, {
          status: doc.status,
          failureReason: doc.failure_reason,
          reviewTaskId: doc.review_task_id ?? null,
          reviewTaskClaimedByOther: Boolean(doc.review_task_claimed_by_other),
          pollTimedOut: false,
          pollErrorRetryable: false,
          error: undefined,
        })
        setSelectedDoc((prev) => (prev && prev.document_id === doc.document_id ? doc : prev))
        if (isPollableStatus(doc.status)) {
          const elapsed = Date.now() - startedAt
          if (elapsed >= POLL_TIMEOUT_MS) {
            updateEntry(localId, { pollTimedOut: true })
            return
          }
          const nextDelay = Math.min(currentDelayMs * 2, MAX_POLL_MS)
          const remaining = POLL_TIMEOUT_MS - elapsed
          const waitMs = Math.min(nextDelay, remaining)
          schedule(waitMs, nextDelay)
        }
      } catch (err) {
        if (!mountedRef.current) return
        if (err instanceof ApiError && err.status === 401) {
          updateEntry(localId, {
            error: 'Session expired, sign in again',
            pollErrorRetryable: false,
          })
          return
        }
        const retryable = !(err instanceof ApiError) || err.status >= 500
        if (retryable && errorRetries < MAX_ERROR_RETRIES) {
          errorRetries += 1
          const elapsed = Date.now() - startedAt
          if (elapsed < POLL_TIMEOUT_MS) {
            const nextDelay = Math.min(currentDelayMs * 2, MAX_POLL_MS)
            const remaining = POLL_TIMEOUT_MS - elapsed
            schedule(Math.min(nextDelay, remaining), nextDelay)
            return
          }
        }
        updateEntry(localId, {
          error: retryable
            ? 'Could not check status.'
            : err instanceof ApiError
              ? err.detail
              : 'Could not check status.',
          pollErrorRetryable: retryable,
        })
      }
    }

    schedule(immediate ? 0 : INITIAL_POLL_MS, INITIAL_POLL_MS)
  }

  function handleFilesSelected(files: File[]) {
    setBatchLimitMessage(null)
    setStagedFiles((prev) => {
      const seen = new Set(prev.map((f) => `${f.name}:${f.size}:${f.lastModified}`))
      const additions = files.filter((f) => !seen.has(`${f.name}:${f.size}:${f.lastModified}`))
      const room = Math.max(0, maxFilesPerBatch - prev.length)
      if (additions.length > room) {
        const dropped = additions.length - room
        setBatchLimitMessage(
          `Only ${maxFilesPerBatch} files per batch. ${dropped} were not added; upload them as a second batch.`,
        )
      }
      return [...prev, ...additions.slice(0, room)]
    })
  }

  function handleRemoveStaged(index: number) {
    setStagedFiles((prev) => prev.filter((_, i) => i !== index))
  }

  async function uploadSingleFile(file: File, localId: string, batchId: string) {
    updateEntry(localId, { status: 'HASHING', progressPct: 10, error: undefined })
    try {
      const sha256 = await sha256Hex(file)
      const contentType = file.type || 'application/octet-stream'
      const reg = await api.registerDocument({
        sha256,
        size_bytes: file.size,
        filename: file.name,
        content_type: contentType,
        upload_batch_id: batchId,
      })

      if (reg.duplicate) {
        const existing = await api.getDocument(reg.document_id)
        setSelectedDoc(existing)
        updateEntry(localId, {
          documentId: reg.document_id,
          status: existing.status,
          progressPct: 100,
          failureReason: existing.failure_reason,
          reviewTaskId: existing.review_task_id ?? null,
          reviewTaskClaimedByOther: Boolean(existing.review_task_claimed_by_other),
          duplicate: true,
          existingDocument: existing,
        })
        if (isPollableStatus(existing.status)) {
          startPolling(localId, reg.document_id)
        }
        return
      }

      if (!reg.upload_url) {
        throw new Error('Missing presigned upload URL')
      }
      updateEntry(localId, { documentId: reg.document_id, status: 'UPLOADING', progressPct: 50 })
      const putRes = await fetch(reg.upload_url, {
        method: 'PUT',
        headers: { 'Content-Type': contentType },
        body: file,
      })
      if (!putRes.ok) {
        throw new Error(`Object storage upload failed (${putRes.status})`)
      }
      const done = await api.completeDocument(reg.document_id)
      updateEntry(localId, {
        documentId: done.document_id,
        status: done.status,
        progressPct: 100,
      })
      if (isPollableStatus(done.status)) {
        startPolling(localId, done.document_id)
      }
    } catch (err) {
      updateEntry(localId, {
        status: 'ERROR',
        progressPct: undefined,
        error: err instanceof ApiError ? err.detail : err instanceof Error ? err.message : 'Upload failed',
      })
    }
  }

  async function handleUpload() {
    if (stagedFiles.length === 0 || busy) return
    const batch = stagedFiles
    const batchId = crypto.randomUUID()
    setActiveBatchId(batchId)
    setStagedFiles([])
    setBusy(true)

    const queue = batch.map((file) => {
      const localId = `${file.name}-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
      return { file, localId }
    })
    setEntries((prev) => [
      ...queue.map(({ file, localId }) => ({
        localId,
        filename: file.name,
        file,
        status: 'HASHING',
        progressPct: 10,
      })),
      ...prev,
    ])

    let nextIdx = 0
    const workerCount = Math.min(MAX_PARALLEL_UPLOADS, queue.length)
    await Promise.all(
      Array.from({ length: workerCount }, async () => {
        while (nextIdx < queue.length) {
          const item = queue[nextIdx]
          nextIdx += 1
          await uploadSingleFile(item.file, item.localId, batchId)
        }
      }),
    )
    setBusy(false)
  }

  function handleRetryUpload(entry: UploadEntry) {
    if (!entry.file) return
    const batchId = activeBatchId ?? crypto.randomUUID()
    if (!activeBatchId) setActiveBatchId(batchId)
    void uploadSingleFile(entry.file, entry.localId, batchId)
  }

  async function handleUnlockPdf(localId: string, documentId: string, password: string) {
    updateEntry(localId, { error: undefined })
    try {
      const res = await api.unlockDocumentPdf(documentId, password)
      updateEntry(localId, { status: res.status, error: undefined })
      if (isPollableStatus(res.status)) {
        startPolling(localId, documentId)
      }
    } catch (err) {
      updateEntry(localId, {
        error: err instanceof ApiError ? err.detail : 'Failed to unlock PDF',
      })
    }
  }

  async function resolveReviewTaskId(
    documentId: string,
    knownTaskId?: string | null,
  ): Promise<string | null> {
    if (knownTaskId) return knownTaskId
    const doc = await api.getDocument(documentId)
    return doc.review_task_id ?? null
  }

  function handleRetryPoll(localId: string, documentId: string) {
    updateEntry(localId, { error: undefined, pollErrorRetryable: false })
    startPolling(localId, documentId, true)
  }

  async function handleReviewNow(documentId: string, knownTaskId?: string | null) {
    setReviewError(null)
    try {
      const taskId = await resolveReviewTaskId(documentId, knownTaskId)
      if (!taskId) {
        setReviewError('Review task is not ready yet; check the Review queue.')
        return
      }
      navigate(`/review/${taskId}`)
    } catch (err) {
      setReviewError(err instanceof ApiError ? err.detail : 'Failed to open review task')
    }
  }

  const allowReview = canReview()
  const readyEntries = entries.filter(
    (e) => e.status === 'NEEDS_REVIEW' && Boolean(e.documentId) && !e.reviewTaskClaimedByOther,
  )

  async function handleReviewAll() {
    if (readyEntries.length === 0) return
    setReviewError(null)
    const [first, ...rest] = readyEntries
    try {
      const taskId = await resolveReviewTaskId(first.documentId!, first.reviewTaskId)
      if (!taskId) {
        setReviewError('Review task is not ready yet; check the Review queue.')
        return
      }
      navigate(`/review/${taskId}?batch=1`, {
        state: { uploadBatchDocIds: rest.map((e) => e.documentId!) },
      })
    } catch (err) {
      setReviewError(err instanceof ApiError ? err.detail : 'Failed to open review batch')
    }
  }

  const refreshEntries = useCallback(() => {
    for (const entry of entriesRef.current) {
      if (
        entry.documentId &&
        (entry.status === 'NEEDS_REVIEW' ||
          entry.status === 'EGRESS_BLOCKED' ||
          entry.status === 'PASSWORD_REQUIRED')
      ) {
        const { localId, documentId } = entry
        void api
          .getDocument(documentId)
          .then((doc) => {
            if (!mountedRef.current) return
            updateEntry(localId, {
              status: doc.status,
              failureReason: doc.failure_reason,
              reviewTaskId: doc.review_task_id ?? null,
              reviewTaskClaimedByOther: Boolean(doc.review_task_claimed_by_other),
            })
            if (isPollableStatus(doc.status)) {
              startPolling(localId, documentId)
            }
          })
          .catch(() => {})
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <UploadContext.Provider
      value={{
        stagedFiles,
        entries,
        selectedDoc,
        busy,
        reviewError,
        batchLimitMessage,
        maxFilesPerBatch,
        activeBatchId,
        allowReview,
        readyEntries,
        handleFilesSelected,
        handleRemoveStaged,
        handleUpload,
        handleRetryUpload,
        handleUnlockPdf,
        handleRetryPoll,
        handleReviewNow,
        handleReviewAll,
        refreshEntries,
      }}
    >
      {children}
    </UploadContext.Provider>
  )
}
