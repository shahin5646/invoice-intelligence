import { useEffect } from 'react'
import { useNavigate } from 'react-router'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { UploadDropzone } from '@/components/upload/UploadDropzone'
import { UploadList } from '@/components/upload/UploadList'
import { UploadProvider } from '@/context/UploadContext'
import { useOptionalUpload, useUpload } from '@/context/useUpload'

function formatFileSize(bytes: number): string {
  return bytes < 1048576 ? `${Math.ceil(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`
}

function UploadPageInner() {
  const navigate = useNavigate()
  const {
    stagedFiles,
    entries,
    selectedDoc,
    busy,
    reviewError,
    batchLimitMessage,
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
  } = useUpload()

  useEffect(() => {
    refreshEntries()
  }, [refreshEntries])

  const heading =
    stagedFiles.length === 1 ? '1 file selected' : `${stagedFiles.length} files selected`

  return (
    <main className="mx-auto flex max-w-6xl flex-col gap-6 px-6 pt-8 pb-12">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-col gap-1.5">
          <h1 className="m-0 text-2xl font-bold tracking-[-0.01em] text-[#0F172A]">Upload documents</h1>
          <p className="m-0 text-[#475569]">Add invoices to be read and checked.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          {allowReview && activeBatchId && readyEntries.length >= 1 && (
            <Button
              type="button"
              variant="outline"
              onClick={() => navigate(`/review?batch=${activeBatchId}`)}
            >
              Review batch
            </Button>
          )}
          {allowReview && readyEntries.length >= 2 && (
            <Button type="button" onClick={() => void handleReviewAll()}>
              Review all ({readyEntries.length})
            </Button>
          )}
        </div>
      </div>

      {batchLimitMessage && (
        <Card role="status" className="border-amber-300 bg-amber-50 text-sm text-amber-950">
          {batchLimitMessage}
        </Card>
      )}

      {reviewError && (
        <Card role="alert" className="border-red-300 bg-red-50 text-sm text-red-900">
          {reviewError}
        </Card>
      )}

      <UploadDropzone disabled={busy} onFilesSelected={handleFilesSelected} />

      {stagedFiles.length > 0 && (
        <section
          aria-label="Selected files"
          className="flex flex-col gap-2 rounded-xl border border-[#E2E8F0] bg-white p-4"
        >
          <h2 className="m-0 text-sm font-semibold text-[#0F172A]">{heading}</h2>
          {stagedFiles.map((file, idx) => (
            <div
              key={`${file.name}-${file.size}-${file.lastModified}`}
              className="flex items-center gap-3 border-t border-[#E2E8F0] pt-2"
            >
              <span className="min-w-0 flex-1 truncate font-medium text-[#0F172A]">{file.name}</span>
              <span className="text-[13px] text-[#475569]">{formatFileSize(file.size)}</span>
              <button
                type="button"
                disabled={busy}
                onClick={() => handleRemoveStaged(idx)}
                className="btn min-h-[44px] cursor-pointer border-0 bg-white px-3 text-sm font-medium text-[#B91C1C]"
              >
                Remove
              </button>
            </div>
          ))}
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleUpload()}
            className="btn-primary min-h-[44px] cursor-pointer self-end rounded-lg border-0 bg-[#0F172A] px-5 text-sm font-semibold text-white disabled:opacity-50"
          >
            {busy ? 'Uploading...' : 'Upload'}
          </button>
        </section>
      )}

      <UploadList
        entries={entries}
        onUnlockPdf={handleUnlockPdf}
        onReviewNow={handleReviewNow}
        onRetryPoll={handleRetryPoll}
        onRetryUpload={handleRetryUpload}
        allowReview={allowReview}
      />

      {selectedDoc && (
        <Card aria-label="Existing document">
          <h2 className="text-sm font-semibold text-[#0F172A]">Existing Document Opened</h2>
          <dl className="mt-2 grid grid-cols-2 gap-2 text-sm sm:grid-cols-4">
            <div>
              <dt className="text-xs text-[#475569]">ID</dt>
              <dd className="truncate font-mono text-xs text-[#0F172A]">{selectedDoc.document_id}</dd>
            </div>
            <div>
              <dt className="text-xs text-[#475569]">Status</dt>
              <dd className="text-[#0F172A]">{selectedDoc.status}</dd>
            </div>
            <div>
              <dt className="text-xs text-[#475569]">Type</dt>
              <dd className="text-[#0F172A]">{selectedDoc.doc_type ?? '—'}</dd>
            </div>
            <div>
              <dt className="text-xs text-[#475569]">Run</dt>
              <dd className="text-[#0F172A]">{selectedDoc.current_run}</dd>
            </div>
          </dl>
        </Card>
      )}

      <Card aria-label="Data handling and retention notice" className="border-[#E2E8F0] bg-white">
        <p className="text-xs text-[#475569]">
          <strong className="text-[#0F172A]">Privacy &amp; Retention:</strong> Uploaded documents are
          isolated to your organization, checked with the configured antivirus mode (EICAR
          test-signature check by default, or ClamAV when <code>ANTIVIRUS_MODE=clamd</code>), and
          automatically purged after the configured retention window.
        </p>
      </Card>
    </main>
  )
}

export function UploadPage() {
  const ctx = useOptionalUpload()
  if (!ctx) {
    return (
      <UploadProvider>
        <UploadPageInner />
      </UploadProvider>
    )
  }
  return <UploadPageInner />
}
