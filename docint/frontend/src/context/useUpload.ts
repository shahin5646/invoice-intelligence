import { createContext, useContext } from 'react'
import type { UploadEntry } from '@/components/upload/UploadList'
import type { DocumentDetailResponse } from '@/lib/api'

export interface UploadContextValue {
  stagedFiles: File[]
  entries: UploadEntry[]
  selectedDoc: DocumentDetailResponse | null
  busy: boolean
  reviewError: string | null
  batchLimitMessage: string | null
  maxFilesPerBatch: number
  activeBatchId: string | null
  allowReview: boolean
  readyEntries: UploadEntry[]
  handleFilesSelected: (files: File[]) => void
  handleRemoveStaged: (index: number) => void
  handleUpload: () => Promise<void>
  handleRetryUpload: (entry: UploadEntry) => void
  handleUnlockPdf: (localId: string, documentId: string, password: string) => Promise<void>
  handleRetryPoll: (localId: string, documentId: string) => void
  handleReviewNow: (documentId: string, knownTaskId?: string | null) => Promise<void>
  handleReviewAll: () => Promise<void>
  refreshEntries: () => void
}

export const UploadContext = createContext<UploadContextValue | null>(null)

export function useOptionalUpload(): UploadContextValue | null {
  return useContext(UploadContext)
}

export function useUpload(): UploadContextValue {
  const ctx = useContext(UploadContext)
  if (!ctx) {
    throw new Error('useUpload must be used within an UploadProvider')
  }
  return ctx
}
