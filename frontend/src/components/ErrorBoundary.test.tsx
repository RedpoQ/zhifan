import { useState, type ReactNode } from 'react'
import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { ErrorBoundary } from '@/components/ErrorBoundary'

afterEach(() => {
  vi.restoreAllMocks()
})

describe('ErrorBoundary', () => {
  it('shows recovery UI and keeps the original render error in the console', () => {
    const failure = new Error('injected render failure')
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => undefined)
    function BrokenChild(): ReactNode {
      throw failure
    }

    render(
      <ErrorBoundary fallback={(_error, reset) => (
        <div role="alert">
          <p>这块内容暂时无法显示。</p>
          <button onClick={reset}>重新加载这块</button>
        </div>
      )}>
        <BrokenChild />
      </ErrorBoundary>,
    )

    expect(screen.getByRole('alert')).toHaveTextContent('这块内容暂时无法显示。')
    expect(screen.getByRole('button', { name: '重新加载这块' })).toBeInTheDocument()
    expect(consoleError).toHaveBeenCalledWith(
      'ErrorBoundary caught a render error:',
      failure,
      expect.any(String),
    )
  })

  it('remounts its child when recovery is requested', () => {
    let mounts = 0
    let mountsBeforeReset = 0
    let shouldThrow = true
    function ThrowsUntilReloaded() {
      const [mount] = useState(() => ++mounts)
      if (shouldThrow) throw new Error('render fails until reload')
      return <p>重新挂载次数：{mount}</p>
    }

    vi.spyOn(console, 'error').mockImplementation(() => undefined)
    render(
      <ErrorBoundary fallback={(_error, reset) => (
        <button onClick={() => {
          mountsBeforeReset = mounts
          shouldThrow = false
          reset()
        }}>重新加载这块</button>
      )}>
        <ThrowsUntilReloaded />
      </ErrorBoundary>,
    )

    fireEvent.click(screen.getByRole('button', { name: '重新加载这块' }))
    expect(screen.getByText(`重新挂载次数：${mountsBeforeReset + 1}`)).toBeInTheDocument()
  })

  it('does not render fallback or change a normally rendering child', () => {
    render(
      <ErrorBoundary fallback={() => <p>错误恢复界面</p>}>
        <button>正常内容</button>
      </ErrorBoundary>,
    )

    expect(screen.getByRole('button', { name: '正常内容' })).toBeInTheDocument()
    expect(screen.queryByText('错误恢复界面')).not.toBeInTheDocument()
  })
})
