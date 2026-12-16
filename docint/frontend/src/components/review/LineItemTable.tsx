interface LineItemRow {
  description?: unknown
  quantity?: unknown
  unit_price?: unknown
  amount?: unknown
  tax_rate?: unknown
  tax_amount?: unknown
}

export function LineItemTable({ items }: { items: LineItemRow[] }) {
  if (items.length === 0) return null

  return (
    <div className="overflow-x-auto rounded-md border border-slate-200 bg-white">
      <table className="w-full text-left text-xs">
        <thead className="border-b border-slate-200 bg-slate-50 text-slate-600">
          <tr>
            <th className="px-3 py-2">Description</th>
            <th className="px-3 py-2">Qty</th>
            <th className="px-3 py-2">Unit price</th>
            <th className="px-3 py-2">Amount</th>
            <th className="px-3 py-2">Tax</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200">
          {items.map((row, idx) => (
            <tr key={idx}>
              <td className="px-3 py-2 text-slate-900">{String(row.description ?? '—')}</td>
              <td className="px-3 py-2 font-mono text-slate-700">{String(row.quantity ?? '—')}</td>
              <td className="px-3 py-2 font-mono text-slate-700">{String(row.unit_price ?? '—')}</td>
              <td className="px-3 py-2 font-mono text-slate-900">{String(row.amount ?? '—')}</td>
              <td className="px-3 py-2 font-mono text-slate-700">{String(row.tax_amount ?? '—')}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
