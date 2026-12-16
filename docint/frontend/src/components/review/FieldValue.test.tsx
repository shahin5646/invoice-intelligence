import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { FieldValue } from '@/components/review/FieldValue'
import type { ReviewField } from '@/lib/api'

function makeField(overrides: Partial<ReviewField> = {}): ReviewField {
  return {
    path: 'grand_total',
    value: '431250.00',
    printed: '4,31,250.00',
    currency: 'BDT',
    evidence: [{ page: 1, line_id: 'p1.17', bbox: [0.5, 0.8, 0.9, 0.85] }],
    flags: [],
    source: 'model',
    ...overrides,
  }
}

describe('FieldValue', () => {
  it('renders amounts as exact API strings without reformatting', () => {
    const { rerender } = render(<FieldValue field={makeField({ value: '431250.00' })} />)
    expect(screen.getByTestId('field-value-grand_total').textContent).toBe('431250.00')

    rerender(<FieldValue field={makeField({ value: '1500000.00' })} />)
    expect(screen.getByTestId('field-value-grand_total').textContent).toBe('1500000.00')
  })

  it('renders document text with script or HTML tags as escaped plain text', () => {
    const payload = '<script>alert("xss")</script><b>Acme</b>'
    const { container } = render(
      <FieldValue
        field={makeField({
          path: 'supplier_name',
          value: payload,
          printed: payload,
          currency: null,
        })}
      />,
    )
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(screen.getByTestId('field-value-supplier_name').textContent).toBe(payload)
  })

  it('renders not_evaluated issues visibly without crashing', () => {
    render(
      <FieldValue
        field={makeField({ path: 'tax_lines[0].rate', value: null, printed: null, currency: null })}
        issues={[
          {
            rule_id: 'B03',
            severity: 'not_evaluated',
            fields: ['tax_lines[0].rate'],
            message: 'B03 not evaluated: VAT rate is missing',
          },
        ]}
      />,
    )
    expect(screen.getByRole('note').textContent).toContain('B03 [not evaluated]: B03 not evaluated: VAT rate is missing')
  })
})
