import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { FieldEditor } from '@/components/review/FieldEditor'

describe('FieldEditor', () => {
  it('blocks submission until a reason code is selected', () => {
    const onSave = vi.fn()
    const onCancel = vi.fn()
    render(
      <FieldEditor
        fieldPath="invoice_number"
        initialValue="INV-100"
        onSave={onSave}
        onCancel={onCancel}
      />,
    )

    const saveBtn = screen.getByRole('button', { name: /save edit/i })
    expect(saveBtn).toBeDisabled()

    fireEvent.change(screen.getByLabelText(/corrected value/i), { target: { value: 'INV-101' } })
    expect(saveBtn).toBeDisabled()
    expect(onSave).not.toHaveBeenCalled()

    fireEvent.change(screen.getByLabelText(/reason code/i), { target: { value: 'ocr_misread' } })
    expect(saveBtn).not.toBeDisabled()
    fireEvent.click(saveBtn)

    expect(onSave).toHaveBeenCalledWith({
      field_path: 'invoice_number',
      new_value: 'INV-101',
      reason_code: 'ocr_misread',
    })
  })
})
