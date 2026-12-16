import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ReviewForm } from '@/components/review/ReviewForm'
import type { ReviewField } from '@/lib/api'

const FIELDS: ReviewField[] = [
  {
    path: 'supplier_tax_id',
    value: '1234567890101',
    printed: '1234567890101',
    currency: null,
    evidence: [],
    flags: ['B01'],
    source: 'model',
  },
  {
    path: 'invoice_number',
    value: 'INV-100',
    printed: 'INV-100',
    currency: null,
    evidence: [],
    flags: [],
    source: 'model',
  },
  {
    path: 'grand_total',
    value: '1150.00',
    printed: '1150.00',
    currency: 'BDT',
    evidence: [],
    flags: ['V09'],
    source: 'model',
  },
]

describe('ReviewForm', () => {
  it('accepts a flagged field on Enter and moves focus to the next flagged field', () => {
    const onSelectField = vi.fn()
    render(
      <ReviewForm
        fields={FIELDS}
        issues={[]}
        selectedPath="supplier_tax_id"
        corrections={{}}
        onSelectField={onSelectField}
        onSaveCorrection={vi.fn()}
      />,
    )

    const firstFlagged = screen.getByTestId('field-row-supplier_tax_id')
    const secondFlagged = screen.getByTestId('field-row-grand_total')

    firstFlagged.focus()
    fireEvent.keyDown(firstFlagged, { key: 'Enter' })

    expect(firstFlagged).toHaveAttribute('data-accepted', 'true')
    expect(document.activeElement).toBe(secondFlagged)
    expect(onSelectField).toHaveBeenCalledWith(FIELDS[2])
  })
})
