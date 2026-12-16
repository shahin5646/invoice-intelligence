import { useState, type ChangeEvent, type DragEvent } from 'react'

interface UploadDropzoneProps {
  disabled?: boolean
  onFilesSelected: (files: File[]) => void
}

export function UploadDropzone({ disabled = false, onFilesSelected }: UploadDropzoneProps) {
  const [dragging, setDragging] = useState(false)

  function handleChange(event: ChangeEvent<HTMLInputElement>) {
    const files = event.target.files ? Array.from(event.target.files) : []
    if (files.length > 0) {
      onFilesSelected(files)
      event.target.value = ''
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault()
    setDragging(false)
    if (disabled) return
    const files = Array.from(event.dataTransfer.files)
    if (files.length > 0) {
      onFilesSelected(files)
    }
  }

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault()
        if (!disabled) setDragging(true)
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={handleDrop}
      className={`flex flex-col items-center gap-3 rounded-xl border-2 border-dashed px-6 py-14 text-center transition-colors ${
        dragging ? 'border-[#0F172A] bg-slate-100' : 'border-[#94A3B8] bg-white'
      }`}
    >
      <svg
        aria-hidden="true"
        width="36"
        height="36"
        viewBox="0 0 24 24"
        fill="none"
        stroke="#475569"
        strokeWidth="1.5"
      >
        <path d="M12 16V4M7 9l5-5 5 5M4 17v3h16v-3" />
      </svg>
      <label htmlFor="files" className="text-base font-semibold text-[#0F172A]">
        Choose files to upload
      </label>
      <input
        id="files"
        type="file"
        accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.webp"
        multiple
        onChange={handleChange}
        disabled={disabled}
        className="min-h-[44px] max-w-full cursor-pointer text-sm text-[#334155] file:mr-3 file:min-h-[36px] file:cursor-pointer file:rounded-md file:border file:border-[#CBD5E1] file:bg-[#F8FAFC] file:px-3 file:text-sm file:font-medium file:text-[#0F172A] hover:file:bg-[#E2E8F0]"
      />
      <span className="text-[13px] text-[#475569]">
        PDF, PNG, JPG, TIFF, or WebP — up to 10 MB per file, 5 pages max
      </span>
    </div>
  )
}
