import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'

import { AgentToggle } from '@/components/layout/AgentToggle'
import { getChromeLayout, resetChromeLayout } from '@/lib/chrome/layout-preferences'

describe('AgentToggle', () => {
  beforeEach(() => {
    localStorage.clear()
    resetChromeLayout()
  })

  it('renders visible 教练 label with unified aria-label/title and opens coach dock on click', () => {
    render(<AgentToggle />)

    const button = screen.getByRole('button', { name: '打开教练' })
    expect(button).toHaveTextContent('教练')
    expect(button.getAttribute('title')).toMatch(/^打开教练（(?:⌘|Ctrl\+)\\）$/)
    expect(button).toHaveAttribute('aria-controls', 'agent-dock')
    expect(button).toHaveAttribute('aria-expanded', 'false')

    fireEvent.click(button)

    expect(getChromeLayout().agentOpen).toBe(true)
    expect(button).toHaveAttribute('aria-expanded', 'true')
  })

  it('supports compact icon-only mode for narrow rail without visible text label', () => {
    render(<AgentToggle compact />)

    const button = screen.getByRole('button', { name: '打开教练' })
    expect(button.getAttribute('title')).toMatch(/^打开教练（(?:⌘|Ctrl\+)\\）$/)
    expect(button).toHaveAttribute('aria-controls', 'agent-dock')
    expect(button).not.toHaveTextContent('教练')
  })
})
