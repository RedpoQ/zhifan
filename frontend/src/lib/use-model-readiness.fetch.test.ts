/**
 * #1227 的请求次数证据：**不用 mock 计数，用真实 fetch 打到一个真实服务端**上数请求。
 *
 * 为什么单独一份而不是并进 `use-model-readiness.test.ts`：那一份把
 * `getAgentCapability` / `getConfigStatus` 换成 `vi.fn()`，数到的是「我们自己调了几次
 * 函数」。验收说的是「同一应用生命周期内不重复请求相同能力状态」，那要数的是**真正
 * 发出去的 HTTP 请求**——传输层是否合并、是否重试、URL 是否拼错，mock 都看不见。
 *
 * 服务端只回两份固定事实并记录命中次数，用例据此断言：
 * 同一份可用事实在两个消费者同时挂载时只发一轮；卸载后重挂载复用不复发；
 * 没有消费者时的配置变更不发请求，下次挂载才发。
 */
import { createServer, type IncomingMessage, type Server } from 'node:http'
import type { AddressInfo } from 'node:net'

import { act, renderHook, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const CAPABILITY_PATH = '/api/agent/capability'
const CONFIG_STATUS_PATH = '/api/desktop/config/status'

const readyCapability = {
  runtime_ready: true,
  runtime_state: 'ready',
  profile_ready: true,
  credential_configured: true,
  reason: null,
  selectionReady: true,
  // The capability read carries the desktop-config block, so a page that needs
  // both facts makes one request (#1226). This is the shape the backend answers.
  desktopConfig: {
    configured: true,
    provider: 'deepseek',
    has_api_key: true,
    base_url: 'https://api.deepseek.com',
    model: 'deepseek-chat',
    llm_enabled: true,
    state: 'configured',
    last_test_message: null,
  },
}

type Counts = { capability: number; configStatus: number }

let server: Server | null = null
let counts: Counts = { capability: 0, configStatus: 0 }
let respond: (path: string) => { status: number; body: unknown } = () => ({ status: 200, body: {} })

function handle(request: IncomingMessage): { status: number; body: unknown } {
  const path = (request.url ?? '').split('?')[0]
  if (path === CAPABILITY_PATH) counts.capability += 1
  if (path === CONFIG_STATUS_PATH) counts.configStatus += 1
  return respond(path)
}

async function startServer(): Promise<string> {
  const next = createServer((request, response) => {
    const result = handle(request)
    response.writeHead(result.status, { 'content-type': 'application/json' })
    response.end(JSON.stringify(result.body))
  })
  await new Promise<void>((resolve) => next.listen(0, '127.0.0.1', resolve))
  server = next
  const { port } = next.address() as AddressInfo
  return `http://127.0.0.1:${port}`
}

/** 每次用例都在干净的模块图上加载：`transport.ts` 在模块求值时就算好 base URL。 */
async function loadReadiness(origin: string) {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE_URL', origin)
  const module = await import('./use-model-readiness')
  module.resetModelReadinessForTests()
  return module
}

beforeEach(() => {
  counts = { capability: 0, configStatus: 0 }
  respond = (path) =>
    path === CAPABILITY_PATH
      ? { status: 200, body: readyCapability }
      : { status: 200, body: { configured: true } }
})

afterEach(async () => {
  vi.unstubAllEnvs()
  vi.resetModules()
  if (!server) return
  const closing = server
  server = null
  await new Promise<void>((resolve) => closing.close(() => resolve()))
})

describe('useModelReadiness 真实请求次数 (#1227)', () => {
  it('同一份可用事实：两个消费者只发一轮请求，重挂载复用不复发', async () => {
    const origin = await startServer()
    const { useModelReadiness } = await loadReadiness(origin)

    const first = renderHook(() => useModelReadiness())
    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    await waitFor(() => expect(second.result.current.loading).toBe(false))

    expect(first.result.current.blockedReason).toBeNull()
    expect(second.result.current.blockedReason).toBeNull()
    expect(counts).toEqual({ capability: 1, configStatus: 0 })

    first.unmount()
    second.unmount()

    const remounted = renderHook(() => useModelReadiness())
    await waitFor(() => expect(remounted.result.current.loading).toBe(false))
    expect(remounted.result.current.blockedReason).toBeNull()
    expect(counts).toEqual({ capability: 1, configStatus: 0 })
  })

  it('没有消费者时的配置变更不发请求，下次挂载才读一次', async () => {
    const origin = await startServer()
    const { notifyModelConfigChanged, useModelReadiness } = await loadReadiness(origin)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    first.unmount()
    expect(counts).toEqual({ capability: 1, configStatus: 0 })

    act(() => {
      notifyModelConfigChanged()
    })
    expect(counts).toEqual({ capability: 1, configStatus: 0 })

    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(second.result.current.loading).toBe(false))
    expect(counts).toEqual({ capability: 2, configStatus: 0 })
  })

  it('已就绪配置上切窗口不再发请求；配置读不到时回到前台自己重读', async () => {
    const origin = await startServer()
    const { useModelReadiness } = await loadReadiness(origin)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(counts).toEqual({ capability: 1, configStatus: 0 })

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(counts).toEqual({ capability: 1, configStatus: 0 })

    // 能力端点不再带配置块（旧后端）：没有第二份答案可携带，才回落到单独读一次。
    const { desktopConfig: _carried, ...withoutBlock } = readyCapability
    respond = (path) =>
      path === CAPABILITY_PATH
        ? { status: 200, body: withoutBlock }
        : { status: 500, body: { detail: 'config unreadable' } }
    act(() => {
      result.current.refresh()
    })
    await waitFor(() => expect(counts).toEqual({ capability: 2, configStatus: 1 }))

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await waitFor(() => expect(counts).toEqual({ capability: 3, configStatus: 2 }))
  })

  it('能力端点不带凭证事实时才回落读桌面配置，带事实时不读（#1226）', async () => {
    const origin = await startServer()
    const { useModelReadiness } = await loadReadiness(origin)

    // 旧后端：能力端点既没有 `credential_configured` 也没有 `authentication_ready`。
    respond = (path) =>
      path === CAPABILITY_PATH
        ? {
            status: 200,
            body: {
              runtime_ready: true,
              runtime_state: 'ready',
              profile_ready: true,
              reason: null,
              selectionReady: true,
            },
          }
        : { status: 200, body: { configured: true } }

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))

    expect(result.current.blockedReason).toBeNull()
    expect(counts).toEqual({ capability: 1, configStatus: 1 })
  })

  it('assembling 的快速退避有预算，之后转低频探测而不是停手', async () => {
    const origin = await startServer()
    let assembling = true
    respond = (path) => {
      if (path !== CAPABILITY_PATH) return { status: 200, body: { configured: true } }
      return {
        status: 200,
        body: assembling ? { ...readyCapability, runtime_state: 'assembling' } : readyCapability,
      }
    }
    const { MODEL_ASSEMBLING_RETRY_DELAYS_MS, MODEL_ASSEMBLING_SLOW_PROBE_MS, useModelReadiness } =
      await loadReadiness(origin)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.blockedReason).toBe('runtime_loading'))

    const fastBudget = 1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length
    await new Promise((resolve) => setTimeout(resolve, MODEL_ASSEMBLING_RETRY_DELAYS_MS.reduce((a, b) => a + b, 0) + 800))
    await waitFor(() => expect(counts.capability).toBe(fastBudget))

    // 预算用尽后不能再像以前那样彻底静默：服务真的晚了就永远卡在「准备中」。
    // 低频探测的间隔只是变长，不是不再问。
    await waitFor(() => expect(counts.capability).toBeGreaterThan(fastBudget), {
      timeout: MODEL_ASSEMBLING_SLOW_PROBE_MS + 5_000,
    })
    expect(result.current.blockedReason).toBe('runtime_loading')

    // 晚就绪：下一次探测就该把面板从「准备中」放出来，不需要用户去点。
    assembling = false
    await waitFor(() => expect(result.current.blockedReason).toBeNull(), {
      timeout: MODEL_ASSEMBLING_SLOW_PROBE_MS + 5_000,
    })

    const settled = counts.capability
    // 到了 ready 就不再探测：低频也是「直到出现可靠运行时信号为止」。
    await new Promise((resolve) => setTimeout(resolve, 1_500))
    expect(counts.capability).toBe(settled)
  }, 60_000)

  it('卸载后不再探测，不把计时器留在后台', async () => {
    const origin = await startServer()
    respond = (path) =>
      path === CAPABILITY_PATH
        ? { status: 200, body: { ...readyCapability, runtime_state: 'assembling' } }
        : { status: 200, body: { configured: true } }
    const { MODEL_ASSEMBLING_RETRY_DELAYS_MS, MODEL_ASSEMBLING_SLOW_PROBE_MS, useModelReadiness } =
      await loadReadiness(origin)

    const { result, unmount } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.blockedReason).toBe('runtime_loading'))

    await new Promise((resolve) =>
      setTimeout(resolve, MODEL_ASSEMBLING_RETRY_DELAYS_MS.reduce((a, b) => a + b, 0) + 800),
    )
    await waitFor(() => expect(counts.capability).toBe(1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length))

    unmount()
    const atUnmount = counts.capability
    await new Promise((resolve) => setTimeout(resolve, MODEL_ASSEMBLING_SLOW_PROBE_MS + 2_000))
    expect(counts.capability).toBe(atUnmount)
  }, 60_000)
})
