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
  it('supports primary, secondary default, destructive, ghost, and link hierarchy variants', () => {
    render(
      <>
        <Button variant="primary">主动作</Button>
        <Button>默认次级</Button>
        <Button variant="destructive">危险确认</Button>
        <Button variant="ghost">行内动作</Button>
        <Button variant="link">文字链接</Button>
      </>,
    )
    expect(screen.getByRole('button', { name: '主动作' }).className).toContain('bg-[var(--primary)]')
    const secondary = screen.getByRole('button', { name: '默认次级' })
    expect(secondary.className).toContain('border-[var(--border)]')
    expect(secondary.className).not.toContain('bg-[var(--primary)]')
    const destructive = screen.getByRole('button', { name: '危险确认' })
    expect(destructive.className).toContain('border-[var(--error-border)]')
    expect(destructive.className).toContain('bg-[var(--error-bg)]')
    expect(destructive.className).toContain('text-[var(--error-text)]')
    const ghost = screen.getByRole('button', { name: '行内动作' })
    expect(ghost.className).toContain('hover:bg-[var(--state-hover)]')
    expect(ghost.className).not.toContain('border-[var(--border)]')
    const link = screen.getByRole('button', { name: '文字链接' })
    expect(link.className).toContain('text-[var(--primary)]')
    expect(link.className).toContain('hover:underline')
  })
})
