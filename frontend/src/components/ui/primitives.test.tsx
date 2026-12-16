import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { Checkbox } from '@/components/ui/checkbox'
import { Collapse, Disclosure } from '@/components/ui/collapse'
import { Dialog } from '@/components/ui/dialog'
import { Kbd } from '@/components/ui/kbd'
import { Select } from '@/components/ui/select'
import { Spinner } from '@/components/ui/spinner'

describe('UI primitives', () => {
  it('Spinner renders accessible status when label is provided', () => {
    render(<Spinner label="加载中" size="sm" />)
    expect(screen.getByRole('status', { name: '加载中' })).toBeInTheDocument()
  })

  it('Kbd renders keyboard shortcut text', () => {
    render(<Kbd>Ctrl+K</Kbd>)
    expect(screen.getByText('Ctrl+K').tagName).toBe('KBD')
  })

  it('Disclosure toggles open state with aria-expanded', () => {
    render(
      <Disclosure title="高级参数">
        <p>内部内容</p>
      </Disclosure>,
    )
    const button = screen.getByRole('button', { name: '高级参数' })
    expect(button).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('内部内容')).toBeInTheDocument()
  })

  it('Collapse reflects open state via data-open', () => {
    const { container, rerender } = render(<Collapse open={false}>A</Collapse>)
    expect(container.firstChild).toHaveAttribute('data-open', 'false')
    rerender(<Collapse open={true}>A</Collapse>)
    expect(container.firstChild).toHaveAttribute('data-open', 'true')
  })

  it('Select and Checkbox handle change events', () => {
    const onSelect = vi.fn()
    const onCheck = vi.fn()
    render(
      <>
        <Select aria-label="模型" value="a" onChange={(e) => onSelect(e.target.value)}>
          <option value="a">A</option>
          <option value="b">B</option>
        </Select>
        <Checkbox aria-label="启用" checked={false} onChange={(e) => onCheck(e.target.checked)} />
      </>,
    )
    fireEvent.change(screen.getByRole('combobox', { name: '模型' }), { target: { value: 'b' } })
    expect(onSelect).toHaveBeenCalledWith('b')
    fireEvent.click(screen.getByRole('checkbox', { name: '启用' }))
    expect(onCheck).toHaveBeenCalledWith(true)
  })

  it('Dialog closes on Escape and restores focus to trigger', () => {
    const onOpenChange = vi.fn()
    const trigger = document.createElement('button')
    trigger.textContent = '打开'
    document.body.appendChild(trigger)
    trigger.focus()

    const { unmount } = render(
      <Dialog open={true} onOpenChange={onOpenChange} title="确认操作">
        <input aria-label="名称" />
      </Dialog>,
    )
    expect(screen.getByRole('dialog')).toHaveAttribute('aria-modal', 'true')
    expect(document.activeElement).toBe(screen.getByRole('textbox', { name: '名称' }))

    fireEvent.keyDown(window, { key: 'Escape' })
    expect(onOpenChange).toHaveBeenCalledWith(false)

    unmount()
    expect(document.activeElement).toBe(trigger)
    trigger.remove()
  })
})
