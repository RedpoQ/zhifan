import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { ExplainerSandboxFrame } from './ExplainerSandboxFrame'

describe('ExplainerSandboxFrame zoom lightbox', () => {
  it('opens a sandboxed lightbox iframe without allow-same-origin and restores focus on Escape', () => {
    render(
      <ExplainerSandboxFrame
        title="反向传播图解"
        html="<svg viewBox='0 0 100 100'><circle cx='50' cy='50' r='20' /></svg>"
        testId="explainer-frame"
      />,
    )

    const inlineFrame = screen.getByTestId('explainer-frame')
    expect(inlineFrame).toHaveAttribute('sandbox', 'allow-scripts')

    const trigger = screen.getByTestId('explainer-frame-zoom')
    trigger.focus()
    fireEvent.click(trigger)

    const zoomFrame = screen.getByTestId('explainer-zoom-iframe')
    expect(zoomFrame).toHaveAttribute('sandbox', 'allow-scripts')
    expect(zoomFrame.getAttribute('sandbox')).not.toContain('allow-same-origin')

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(screen.queryByTestId('explainer-zoom-lightbox')).not.toBeInTheDocument()
    expect(trigger).toHaveFocus()
  })
})
