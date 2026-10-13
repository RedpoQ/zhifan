import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Button } from './button'

describe('shared Button', () => {
  it('preserves native disabled behavior and visible focus styling', () => {
    const action = vi.fn()
    render(<Button disabled onClick={action}>保存</Button>)
    const button = screen.getByRole('button', { name: '保存' })
    fireEvent.click(button)
    expect(action).not.toHaveBeenCalled()
    expect(button).toBeDisabled()
    expect(button.className).toContain('focus-visible:outline-2')
    expect(button.className).toContain('disabled:opacity-50')
  })
  it('reuses Radix Slot for links and cn for overrides', () => {
    render(<Button asChild variant="secondary" className="rounded-md"><a href="/settings">设置</a></Button>)
    const link = screen.getByRole('link', { name: '设置' })
    expect(link).toHaveAttribute('href', '/settings')
    expect(link).toHaveClass('rounded-md')
    expect(link).not.toHaveClass('rounded-xl')
  })
})
