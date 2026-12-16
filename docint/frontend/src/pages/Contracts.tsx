import { useState, type FormEvent } from 'react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { ApiError, api } from '@/lib/api'

interface ClauseHit {
  id: string
  document_id: string
  clause_id: string
  category: string
  page: number
  quote: string
  rrf_score: number
  rerank_score?: number
}

export function ContractsPage() {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<ClauseHit[]>([])
  const [error, setError] = useState<string | null>(null)
  const [searching, setSearching] = useState(false)

  async function handleSearch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!query.trim()) return
    setError(null)
    setSearching(true)
    try {
      const res = await api.searchContractClauses(query.trim())
      setResults(res.results)
    } catch (err) {
      setError(err instanceof ApiError ? err.detail : 'Clause search failed')
    } finally {
      setSearching(false)
    }
  }

  return (
    <main className="mx-auto max-w-4xl space-y-6 p-6">
      <div>
        <h1 className="text-xl font-semibold text-slate-900">Contract Clause Search</h1>
        <p className="mt-1 text-sm text-slate-600">
          Search verified contract clauses across your tenant workspace (English &amp; Bangladeshi commercial law).
        </p>
      </div>

      <form onSubmit={handleSearch} className="flex gap-3">
        <Input
          aria-label="Clause search query"
          placeholder="e.g. governing law bangladesh, auto-renewal notice, penalty cap"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <Button type="submit" disabled={searching}>
          {searching ? 'Searching...' : 'Search'}
        </Button>
      </form>

      <div aria-live="polite">
        {error && (
          <p role="alert" className="text-sm text-red-700">
            {error}
          </p>
        )}
      </div>

      <div className="space-y-3">
        {results.map((hit) => (
          <Card key={hit.id}>
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <Badge>{hit.category}</Badge>
                <span className="text-xs font-mono text-slate-500">
                  Doc {hit.document_id.slice(0, 8)} · {hit.clause_id} · Page {hit.page}
                </span>
              </div>
              <span className="text-xs text-slate-500">
                Score {(hit.rerank_score ?? hit.rrf_score).toFixed(3)}
              </span>
            </div>
            <p className="mt-2 whitespace-pre-wrap text-sm text-slate-800">{hit.quote}</p>
          </Card>
        ))}
      </div>
    </main>
  )
}
