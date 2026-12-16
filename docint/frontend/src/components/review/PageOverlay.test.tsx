import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { PageOverlay } from '@/components/review/PageOverlay'

describe('PageOverlay', () => {
  it('positions evidence boxes in percentages at any zoom', () => {
    const boxes = [{ page: 1, line_id: 'p1.17', bbox: [0.25, 0.5, 0.75, 0.6] as [number, number, number, number] }]
    const { rerender } = render(
      <PageOverlay imageUrl="http://example.com/p1.png" page={1} boxes={boxes} zoom={1} />,
    )

    const stage1 = screen.getByTestId('page-overlay-stage')
    const box1 = screen.getByTestId('evidence-box-p1.17')
    expect(stage1.style.width).toBe('100%')
    expect(box1.style.left).toBe('25%')
    expect(box1.style.top).toBe('50%')
    expect(box1.style.width).toBe('50%')
    expect(box1.style.height).toBe('10%')

    rerender(<PageOverlay imageUrl="http://example.com/p1.png" page={1} boxes={boxes} zoom={1.5} />)
    expect(screen.getByTestId('page-overlay-stage').style.width).toBe('150%')
    expect(screen.getByTestId('evidence-box-p1.17').style.left).toBe('25%')
    expect(screen.getByTestId('evidence-box-p1.17').style.top).toBe('50%')
  })
})
