import { useState } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ZoomLightbox, ZoomTriggerButton } from './zoom-lightbox'

function Harness() {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <ZoomTriggerButton
        testId="trigger"
        ariaLabel="放大查看示例图"
        onClick={() => setOpen(true)}
      />
      <ZoomLightbox open={open} onOpenChange={setOpen} title="示例图" testId="lb">
        <div data-testid="content">SVG 内容</div>
      </ZoomLightbox>
    </div>
  )
}

describe('ZoomLightbox', () => {
  it('supports button zoom, keyboard +/-/0, Escape close, and focus restoration', () => {
    render(<Harness />)
    const trigger = screen.getByTestId('trigger')
    trigger.focus()
    fireEvent.click(trigger)

    expect(screen.getByRole('dialog')).toBeInTheDocument()
    expect(screen.getByTestId('lb-level')).toHaveTextContent('100%')

    fireEvent.click(screen.getByTestId('lb-in'))
    expect(screen.getByTestId('lb-level')).toHaveTextContent('125%')
    expect(screen.getByTestId('lb-stage')).toHaveAttribute('data-zoom', '1.25')

    fireEvent.click(screen.getByTestId('lb-out'))
    expect(screen.getByTestId('lb-level')).toHaveTextContent('100%')

    const stage = screen.getByTestId('lb-stage')
    fireEvent.keyDown(stage, { key: '+' })
    expect(screen.getByTestId('lb-level')).toHaveTextContent('125%')

    fireEvent.keyDown(stage, { key: '-' })
    expect(screen.getByTestId('lb-level')).toHaveTextContent('100%')

    fireEvent.click(screen.getByTestId('lb-in'))
    fireEvent.keyDown(stage, { key: '0' })
    expect(screen.getByTestId('lb-level')).toHaveTextContent('100%')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })

  it('resets zoom when reopened after closing', () => {
    render(<Harness />)
    fireEvent.click(screen.getByTestId('trigger'))
    fireEvent.click(screen.getByTestId('lb-in'))
    expect(screen.getByTestId('lb-level')).toHaveTextContent('125%')

    fireEvent.keyDown(window, { key: 'Escape' })
    fireEvent.click(screen.getByTestId('trigger'))
    expect(screen.getByTestId('lb-level')).toHaveTextContent('100%')
  })
})
