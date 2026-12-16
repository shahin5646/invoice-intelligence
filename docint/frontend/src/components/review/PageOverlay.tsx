import { Button } from '@/components/ui/button'
import type { EvidenceBox } from '@/lib/api'

interface PageOverlayProps {
  imageUrl: string | null
  page: number
  totalPages?: number
  boxes: EvidenceBox[]
  zoom?: number
  onPageChange?: (nextPage: number) => void
}

export function PageOverlay({
  imageUrl,
  page,
  totalPages = 1,
  boxes,
  zoom = 1,
  onPageChange,
}: PageOverlayProps) {
  const pageBoxes = boxes.filter((b) => b.page === page)

  return (
    <section aria-label="Document page evidence" className="space-y-3">
      <div className="overflow-auto rounded-lg border border-slate-200 bg-slate-100 p-2">
        {imageUrl ? (
          <div
            data-testid="page-overlay-stage"
            className="relative inline-block origin-top-left"
            style={{ width: `${zoom * 100}%` }}
          >
            <img src={imageUrl} alt={`Document page ${page}`} className="block h-auto w-full" />
            {pageBoxes.map((box) => {
              const [x0, y0, x1, y1] = box.bbox
              const pct = (v: number) => `${Math.round(v * 10000) / 100}%`
              return (
                <div
                  key={`${box.page}-${box.line_id}`}
                  data-testid={`evidence-box-${box.line_id}`}
                  aria-label={`Evidence ${box.line_id}`}
                  className="pointer-events-none absolute border-2 border-amber-500 bg-amber-300/25"
                  style={{
                    left: pct(x0),
                    top: pct(y0),
                    width: pct(x1 - x0),
                    height: pct(y1 - y0),
                  }}
                />
              )
            })}
          </div>
        ) : (
          <p className="p-8 text-center text-sm text-slate-500">Page image unavailable.</p>
        )}
      </div>

      {totalPages > 1 && onPageChange && (
        <div className="flex items-center justify-between text-xs text-slate-700">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={page <= 1}
            onClick={() => onPageChange(page - 1)}
          >
            Previous
          </Button>
          <span>
            Page {page} of {totalPages}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={page >= totalPages}
            onClick={() => onPageChange(page + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </section>
  )
}
