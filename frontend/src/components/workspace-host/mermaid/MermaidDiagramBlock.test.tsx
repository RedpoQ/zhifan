import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { MermaidDiagramBlock } from './MermaidDiagramBlock'

const SOURCE = 'flowchart TD\nA[开始] --> B[结束]\n'
const SAFE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text>开始</text></svg>'

type Listener = (event: unknown) => void

class FakeWorker {
  static instances: FakeWorker[] = []
  readonly listeners = new Map<string, Set<Listener>>()
  terminated = false

  constructor() {
    FakeWorker.instances.push(this)
  }

  postMessage(message: unknown): void {
    const typed = message as { id: string }
    const result = {
      ok: true,
      svg: SAFE_SVG,
      diagramType: 'flowchart',
      width: 10,
      height: 10,
      warnings: [],
      normalizedSource: SOURCE,
      textAlternative: SOURCE.trim(),
    }
    for (const listener of this.listeners.get('message') ?? []) {
      listener({ data: { id: typed.id, result } })
    }
  }

  addEventListener(type: string, listener: Listener): void {
    const set = this.listeners.get(type) ?? new Set<Listener>()
    set.add(listener)
    this.listeners.set(type, set)
  }

  removeEventListener(type: string, listener: Listener): void {
    this.listeners.get(type)?.delete(listener)
  }

  terminate(): void {
    this.terminated = true
  }
}

afterEach(() => {
  FakeWorker.instances = []
  vi.unstubAllGlobals()
})

describe('MermaidDiagramBlock 显式入口', () => {
  it('隔离渲染成功时展示 SVG 与文字替代，不生成外链或脚本', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    const fetchMock = vi.fn()
    vi.stubGlobal('fetch', fetchMock)
    const { container } = render(<MermaidDiagramBlock source={SOURCE} title="关系图" />)
    expect(await screen.findByTestId('mermaid-svg')).toBeInTheDocument()
    expect(screen.getByTestId('mermaid-diagram')).toHaveAttribute('data-mermaid-state', 'rendered')
    expect(screen.getByTestId('mermaid-text-alternative').textContent).toBe(SOURCE.trim())
    expect(container.innerHTML).toContain('<svg')
    expect(container.querySelector('script, a, img, iframe')).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('失败时保留文字替代并显示显式原因', async () => {
    vi.stubGlobal('Worker', FakeWorker)
    const { container } = render(
      <MermaidDiagramBlock
        source={'%%{init: {"securityLevel":"loose"}}%%\nflowchart TD\nA-->B'}
        title="危险图"
      />,
    )
    const reason = await screen.findByTestId('mermaid-fallback-reason')
    expect(reason).toHaveAttribute('data-code', 'directive_not_allowed')
    expect(reason.textContent).toContain('图解包含不受支持的配置指令')
    expect(reason.textContent).not.toContain('Mermaid init/config directives')
    expect(screen.getByTestId('mermaid-diagram')).toHaveAttribute('data-mermaid-state', 'degraded')
    expect(screen.getByTestId('mermaid-text-alternative').textContent).toContain('flowchart TD')
    expect(container.querySelector('details')).toHaveAttribute('open')
  })

  it('渲染失败时不展示原始底层异常并保留可读文字学习路径', async () => {
    class FailingWorker extends FakeWorker {
      override postMessage(message: unknown): void {
        const typed = message as { id: string }
        const result = {
          ok: false,
          diagnostic: {
            code: 'render_failed',
            message: 'TypeError: SECRET_INTERNAL_STACK',
            textAlternative: SOURCE.trim(),
          },
        }
        for (const listener of this.listeners.get('message') ?? []) {
          listener({ data: { id: typed.id, result } })
        }
      }
    }
    vi.stubGlobal('Worker', FailingWorker)
    const { container } = render(<MermaidDiagramBlock source={SOURCE} title="失败图" />)
    const reason = await screen.findByTestId('mermaid-fallback-reason')
    expect(reason).toHaveAttribute('data-code', 'render_failed')
    expect(reason.textContent).toContain('图解渲染失败')
    expect(container.textContent).not.toContain('SECRET_INTERNAL_STACK')
    expect(container.textContent).not.toContain('TypeError')
    expect(screen.getByTestId('mermaid-text-alternative').textContent).toBe(SOURCE.trim())
    expect(container.querySelector('details')).toHaveAttribute('open')
  })
})


describe('MermaidDiagramBlock 降级体验（#1144）', () => {
  it('降级使用结构化诊断码并提供继续阅读文字替代与可选重新生成入口', async () => {
    class FailingWorker extends FakeWorker {
      override postMessage(message: unknown): void {
        const typed = message as { id: string }
        const result = {
          ok: false,
          diagnostic: {
            code: 'render_failed',
            message: 'TypeError: INTERNAL_STACK',
            textAlternative: SOURCE.trim(),
          },
        }
        for (const listener of this.listeners.get('message') ?? []) {
          listener({ data: { id: typed.id, result } })
        }
      }
    }
    vi.stubGlobal('Worker', FailingWorker)
    const onRegenerate = vi.fn()
    const { container } = render(
      <MermaidDiagramBlock source={SOURCE} title="失败图" onRegenerate={onRegenerate} />,
    )
    const figure = await screen.findByTestId('mermaid-diagram')
    expect(figure).toHaveAttribute('data-degraded', 'true')
    expect(figure).toHaveAttribute('data-degraded-reason', 'render_failed')
    const alternative = screen.getByTestId('mermaid-text-alternative')
    fireEvent.click(screen.getByTestId('mermaid-continue-reading'))
    expect(document.activeElement).toBe(alternative)
    expect(container.querySelector('details')).toHaveAttribute('open')
    fireEvent.click(screen.getByTestId('mermaid-regenerate'))
    expect(onRegenerate).toHaveBeenCalledTimes(1)
    expect(container.textContent).not.toContain('INTERNAL_STACK')
  })
})
