import { afterEach, describe, expect, it, vi } from 'vitest'

import { MERMAID_LIMITS } from './contract'
import { renderMermaidIsolated } from './isolated-render'

const SOURCE = 'flowchart TD\nA[开始] --> B[结束]\n'
const SAFE_SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><text>开始</text></svg>'

type Listener = (event: unknown) => void

class FakeWorker {
  static instances: FakeWorker[] = []
  static responder:
    | ((worker: FakeWorker, message: { id: string; source: string }) => void)
    | null = null
  readonly posted: unknown[] = []
  readonly listeners = new Map<string, Set<Listener>>()
  terminated = false

  constructor() {
    FakeWorker.instances.push(this)
  }

  postMessage(message: unknown): void {
    this.posted.push(message)
    const typed = message as { id: string; source: string }
    FakeWorker.responder?.(this, typed)
  }

  addEventListener(type: string, listener: Listener): void {
    const set = this.listeners.get(type) ?? new Set<Listener>()
    set.add(listener)
    this.listeners.set(type, set)
  }

  removeEventListener(type: string, listener: Listener): void {
    this.listeners.get(type)?.delete(listener)
  }

  emit(type: string, event: unknown): void {
    for (const listener of this.listeners.get(type) ?? []) listener(event)
  }

  terminate(): void {
    this.terminated = true
  }
}

function resetWorkerStub() {
  FakeWorker.instances = []
  FakeWorker.responder = null
  vi.stubGlobal('Worker', FakeWorker)
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Mermaid 隔离渲染调度', () => {
  it('向独立 Worker 发送源码并接收受检 SVG', async () => {
    resetWorkerStub()
    FakeWorker.responder = (worker, message) => {
      worker.emit('message', {
        data: {
          id: message.id,
          result: {
            ok: true,
            svg: SAFE_SVG,
            diagramType: 'flowchart',
            width: 10,
            height: 10,
            warnings: [],
            normalizedSource: SOURCE,
            textAlternative: SOURCE.trim(),
          },
        },
      })
    }
    const result = await renderMermaidIsolated(SOURCE)
    expect(result).toMatchObject({
      ok: true,
      svg: SAFE_SVG,
      diagramType: 'flowchart',
      textAlternative: SOURCE.trim(),
    })
    expect(FakeWorker.instances).toHaveLength(1)
    expect(FakeWorker.instances[0].posted[0]).toMatchObject({ source: SOURCE })
    expect(FakeWorker.instances[0].terminated).toBe(true)
  })

  it('超时终止 Worker 并降级并保留文字替代', async () => {
    resetWorkerStub()
    vi.useFakeTimers()
    const pending = renderMermaidIsolated(SOURCE, { timeoutMs: 25 })
    expect(FakeWorker.instances).toHaveLength(1)
    await vi.advanceTimersByTimeAsync(25)
    const result = await pending
    expect(result).toMatchObject({
      ok: false,
      diagnostic: {
        code: 'render_timeout',
        textAlternative: SOURCE.trim(),
      },
    })
    expect(FakeWorker.instances[0].terminated).toBe(true)
  })

  it('Worker 异常或返回危险/超限输出时显式降级', async () => {
    resetWorkerStub()
    FakeWorker.responder = (worker) => {
      worker.emit('error', new Error('boom'))
    }
    const failed = await renderMermaidIsolated(SOURCE)
    expect(failed).toMatchObject({
      ok: false,
      diagnostic: { code: 'render_failed', textAlternative: SOURCE.trim() },
    })

    resetWorkerStub()
    FakeWorker.responder = (worker, message) => {
      worker.emit('message', {
        data: {
          id: message.id,
          result: {
            ok: true,
            svg: '<svg><script>alert(1)</script></svg>',
            diagramType: 'flowchart',
            width: 10,
            height: 10,
            warnings: [],
            normalizedSource: SOURCE,
            textAlternative: SOURCE.trim(),
          },
        },
      })
    }
    const unsafe = await renderMermaidIsolated(SOURCE)
    expect(unsafe).toMatchObject({
      ok: false,
      diagnostic: { code: 'unsafe_output', textAlternative: SOURCE.trim() },
    })

    resetWorkerStub()
    FakeWorker.responder = (worker, message) => {
      worker.emit('message', {
        data: {
          id: message.id,
          result: {
            ok: true,
            svg: `<svg>${'x'.repeat(MERMAID_LIMITS.maxOutputLength + 1)}</svg>`,
            diagramType: 'flowchart',
            width: 10,
            height: 10,
            warnings: [],
            normalizedSource: SOURCE,
            textAlternative: SOURCE.trim(),
          },
        },
      })
    }
    const oversized = await renderMermaidIsolated(SOURCE)
    expect(oversized).toMatchObject({
      ok: false,
      diagnostic: { code: 'output_limit_exceeded' },
    })
  })

  it('Worker 返回未知诊断码时按无效载荷降级为稳定错误码', async () => {
    resetWorkerStub()
    FakeWorker.responder = (worker, message) => {
      worker.emit('message', {
        data: {
          id: message.id,
          result: {
            ok: false,
            diagnostic: {
              code: 'unknown_internal_code',
              message: 'raw internal failure',
              textAlternative: SOURCE.trim(),
            },
          },
        },
      })
    }
    const result = await renderMermaidIsolated(SOURCE)
    expect(result).toMatchObject({
      ok: false,
      diagnostic: { code: 'render_failed', textAlternative: SOURCE.trim() },
    })
  })

  it('非法输入与缺少 Worker 环境都不阻塞宿主并返回诊断', async () => {
    resetWorkerStub()
    const invalid = await renderMermaidIsolated('pie title X\n')
    expect(invalid).toMatchObject({
      ok: false,
      diagnostic: { code: 'unsupported_diagram_type', textAlternative: 'pie title X' },
    })
    expect(FakeWorker.instances).toHaveLength(0)

    vi.stubGlobal('Worker', undefined)
    const unavailable = await renderMermaidIsolated(SOURCE)
    expect(unavailable).toMatchObject({
      ok: false,
      diagnostic: { code: 'runtime_unavailable', textAlternative: SOURCE.trim() },
    })
  })
})
