import { render, screen } from '@testing-library/react'
import { BookOpen, Loader2 } from 'lucide-react'
import { describe, expect, it } from 'vitest'

import { Icon } from './icon'
import { ICON_SPEC } from './icon-spec'

describe('shared Icon wrapper', () => {
  it('enforces 18px glyph, 1.5px strokeWidth, and 24x24 transparent frame by default', () => {
    const { container } = render(<Icon icon={BookOpen} />)
    const frame = container.firstElementChild as HTMLElement
    const svg = container.querySelector('svg')

    expect(ICON_SPEC).toEqual({ glyphSize: 18, strokeWidth: 1.5, frameSize: 24 })
    expect(frame).toHaveClass('inline-flex', 'h-6', 'w-6', 'items-center', 'justify-center')
    expect(frame).toHaveAttribute('aria-hidden', 'true')
    expect(frame).not.toHaveAttribute('role')

    expect(svg).not.toBeNull()
    expect(svg).toHaveAttribute('width', '18')
    expect(svg).toHaveAttribute('height', '18')
    expect(svg).toHaveAttribute('stroke-width', '1.5')
    expect(svg).toHaveAttribute('aria-hidden', 'true')
  })

  it('exposes an accessible img role when label is provided and forwards iconClassName', () => {
    render(<Icon icon={Loader2} label="正在加载" iconClassName="animate-spin" />)
    const frame = screen.getByRole('img', { name: '正在加载' })
    const svg = frame.querySelector('svg')

    expect(frame).not.toHaveAttribute('aria-hidden')
    expect(svg).toHaveClass('animate-spin')
    expect(svg).toHaveAttribute('aria-hidden', 'true')
  })
})
