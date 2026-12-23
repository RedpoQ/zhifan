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
    expect(counts).toEqual({ capability: 1, configStatus: 1 })

    first.unmount()
    second.unmount()

    const remounted = renderHook(() => useModelReadiness())
    await waitFor(() => expect(remounted.result.current.loading).toBe(false))
    expect(remounted.result.current.blockedReason).toBeNull()
    expect(counts).toEqual({ capability: 1, configStatus: 1 })
  })

  it('没有消费者时的配置变更不发请求，下次挂载才读一次', async () => {
    const origin = await startServer()
    const { notifyModelConfigChanged, useModelReadiness } = await loadReadiness(origin)

    const first = renderHook(() => useModelReadiness())
    await waitFor(() => expect(first.result.current.loading).toBe(false))
    first.unmount()
    expect(counts).toEqual({ capability: 1, configStatus: 1 })

    act(() => {
      notifyModelConfigChanged()
    })
    expect(counts).toEqual({ capability: 1, configStatus: 1 })

    const second = renderHook(() => useModelReadiness())
    await waitFor(() => expect(second.result.current.loading).toBe(false))
    expect(counts).toEqual({ capability: 2, configStatus: 2 })
  })

  it('已就绪配置上切窗口不再发请求；配置读不到时回到前台自己重读', async () => {
    const origin = await startServer()
    const { useModelReadiness } = await loadReadiness(origin)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.loading).toBe(false))
    expect(counts).toEqual({ capability: 1, configStatus: 1 })

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    expect(counts).toEqual({ capability: 1, configStatus: 1 })

    // 同一份事实里配置读不到：少了凭证回落读法，回到前台要再问一次。
    respond = (path) =>
      path === CAPABILITY_PATH
        ? { status: 200, body: { ...readyCapability, credential_configured: null } }
        : { status: 500, body: { detail: 'config unreadable' } }
    act(() => {
      result.current.refresh()
    })
    await waitFor(() => expect(counts.configStatus).toBe(2))

    act(() => {
      window.dispatchEvent(new Event('focus'))
    })
    await waitFor(() => expect(counts).toEqual({ capability: 3, configStatus: 3 }))
  })

  it('assembling 的退避重读有预算，用尽后不再发请求', async () => {
    const origin = await startServer()
    respond = (path) =>
      path === CAPABILITY_PATH
        ? { status: 200, body: { ...readyCapability, runtime_state: 'assembling' } }
        : { status: 200, body: { configured: true } }
    const { MODEL_ASSEMBLING_RETRY_DELAYS_MS, useModelReadiness } = await loadReadiness(origin)

    const { result } = renderHook(() => useModelReadiness())
    await waitFor(() => expect(result.current.blockedReason).toBe('runtime_loading'))

    const total = MODEL_ASSEMBLING_RETRY_DELAYS_MS.reduce((sum, delay) => sum + delay, 0)
    // 真实计时器：给足预算时间，再确认没有第 N+1 次。
    await new Promise((resolve) => setTimeout(resolve, total + 800))
    await waitFor(() => expect(result.current.blockedReason).toBe('runtime_loading'))

    expect(counts.capability).toBe(1 + MODEL_ASSEMBLING_RETRY_DELAYS_MS.length)
  }, 20_000)
})
