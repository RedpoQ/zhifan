import { createServer } from 'node:http'
import type { AddressInfo } from 'node:net'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  isTauri: false,
  invokeIpc: vi.fn(),
  cancelIpc: vi.fn(),
}))

vi.mock('./desktop-api', () => ({
  isDesktopMode: () => mocks.isTauri,
  invokeIpc: mocks.invokeIpc,
  cancelIpc: mocks.cancelIpc,
}))

async function loadTransport(base = '') {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE_URL', base)
  return import('./transport')
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.resetModules()
  mocks.isTauri = false
  mocks.invokeIpc.mockReset()
  mocks.cancelIpc.mockReset()
})

/**
 * A real server that accepts the request and never answers it. The point of the
 * fixture is that nothing in the test decides when the request ends.
 */
async function hangingServer(): Promise<{ origin: string; close: () => Promise<void> }> {
  const sockets: import('node:net').Socket[] = []
  const server = createServer(() => {
    // Never respond.
  })
  server.on('connection', socket => {
    sockets.push(socket)
  })
  await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
  const { port } = server.address() as AddressInfo
  return {
    origin: `http://127.0.0.1:${port}`,
    close: () =>
      new Promise<void>(resolve => {
        for (const socket of sockets) socket.destroy()
        server.close(() => resolve())
      }),
  }
}

describe('http transport', () => {
  it('assembles the base URL and query string', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const { getTransport } = await loadTransport('http://127.0.0.1:18112///')

    const transport = getTransport()
    expect(transport.kind).toBe('http')
    const response = await transport.send({
      method: 'GET',
      path: '/api/documents',
      query: { limit: '5', q: 'a b' },
    })

    // 纯 GET 的请求形状：只带方法、上限信号与查询串（#538 补回）。不加 body/headers，
    // `objectContaining` 会把它们一起放过，所以逐项钉住。
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('http://127.0.0.1:18112/api/documents?limit=5&q=a+b')
    expect(init.method).toBe('GET')
    expect(init.body).toBeUndefined()
    expect(init.headers).toBeUndefined()
    expect(init.signal).toBeInstanceOf(AbortSignal)
    expect(response).toEqual({ status: 200, contentType: 'application/json', text: '{}' })
  })

  /**
   * #511：直连 HTTP 的请求必须有上限。浏览器构建里没有 Rust 那一层（IPC 的 60 s
   * 兜底在 `src-tauri/src/lib.rs`），所以这条兜底只能在这里。没有它，一个永远不回
   * 话的响应会把调用方吊到进程结束。
   */
  it('ends a request nobody answers at the transport default', async () => {
    const server = await hangingServer()
    try {
      vi.stubEnv('VITE_API_BASE_URL', server.origin)
      vi.useFakeTimers()
      const { getTransport, HTTP_DEFAULT_TIMEOUT_MS } = await import('./transport')

      const pending = getTransport().send({ method: 'POST', path: '/api/notes', json: { title: '草稿' } })
      const settled = expect(pending).rejects.toThrow(`请求超时 (${HTTP_DEFAULT_TIMEOUT_MS}ms)`)
      await vi.advanceTimersByTimeAsync(HTTP_DEFAULT_TIMEOUT_MS)
      await settled
    } finally {
      vi.useRealTimers()
      await server.close()
    }
  })

  it('keeps the budget the caller declared', async () => {
    const server = await hangingServer()
    try {
      vi.stubEnv('VITE_API_BASE_URL', server.origin)
      vi.useFakeTimers()
      const { getTransport } = await import('./transport')

      const pending = getTransport().send({ method: 'GET', path: '/api/documents', timeoutMs: 1000 })
      const settled = expect(pending).rejects.toThrow('请求超时 (1000ms)')
      await vi.advanceTimersByTimeAsync(1000)
      await settled
    } finally {
      vi.useRealTimers()
      await server.close()
    }
  })

  it('gives the upload path the larger default the IPC transport already uses', async () => {
    const { effectiveTimeoutMs, HTTP_DEFAULT_TIMEOUT_MS, HTTP_UPLOAD_TIMEOUT_MS } = await import(
      './transport'
    )

    expect(effectiveTimeoutMs({ method: 'GET', path: '/api/documents' })).toBe(HTTP_DEFAULT_TIMEOUT_MS)
    expect(effectiveTimeoutMs({ method: 'PUT', path: '/api/notes/note-1' })).toBe(
      HTTP_DEFAULT_TIMEOUT_MS
    )
    expect(effectiveTimeoutMs({ method: 'POST', path: '/api/documents/upload' })).toBe(
      HTTP_UPLOAD_TIMEOUT_MS
    )
    expect(
      effectiveTimeoutMs({ method: 'POST', path: '/api/documents/upload', timeoutMs: 5 })
    ).toBe(5)
  })

  it('still lets the caller cancel while the response is outstanding', async () => {
    const server = await hangingServer()
    try {
      vi.stubEnv('VITE_API_BASE_URL', server.origin)
      const { getTransport } = await import('./transport')
      const controller = new AbortController()

      const pending = getTransport().send({
        method: 'GET',
        path: '/api/documents',
        signal: controller.signal,
      })
      // A caller abort is not the transport ceiling: it keeps its own identity.
      const settled = expect(pending).rejects.toMatchObject({ name: 'AbortError' })
      controller.abort()
      await settled
    } finally {
      await server.close()
    }
  })

  it('maps network failures to the backend guidance message', async () => {
    const cause = new TypeError('Failed to fetch')
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(cause))
    const { getTransport } = await loadTransport('http://127.0.0.1:18112')

    await expect(getTransport().send({ method: 'GET', path: '/api/documents' })).rejects.toMatchObject({
      message: '无法连接本地后端服务，请确认 http://127.0.0.1:18112 已启动。',
      cause,
    })
  })

  it('sends form uploads as multipart data', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetchMock)
    const { getTransport } = await loadTransport('http://127.0.0.1:18112')
    const file = new File(['hello'], 'notes.md', { type: 'text/markdown' })

    await getTransport().send({
      method: 'POST',
      path: '/api/documents/upload',
      form: { fields: { title: '第一章' }, file },
    })

    const init = fetchMock.mock.calls[0][1] as RequestInit
    const body = init.body as FormData
    expect(init.method).toBe('POST')
    expect(body).toBeInstanceOf(FormData)
    expect((body.get('file') as File).name).toBe('notes.md')
    expect(body.get('title')).toBe('第一章')
  })
})

describe('ipc transport', () => {
  it('encodes the upload file as base64 and forwards the request fields', async () => {
    mocks.isTauri = true
    let captured: unknown
    mocks.invokeIpc.mockImplementation((request: unknown) => {
      captured = request
      return {
        id: 'ipc-1',
        result: Promise.resolve({
          status: 201,
          contentType: 'application/json',
          body: '{"ok":true}',
        }),
      }
    })
    const { getTransport } = await loadTransport()
    const file = new File(['hello'], 'a.txt', { type: 'text/plain' })

    const transport = getTransport()
    expect(transport.kind).toBe('ipc')
    const response = await transport.send({
      method: 'POST',
      path: '/api/documents/upload',
      form: { fields: { title: 'T' }, file },
      timeoutMs: 180000,
    })

    expect(captured).toEqual({
      method: 'POST',
      path: '/api/documents/upload',
      timeoutMs: 180000,
      form: {
        fields: { title: 'T' },
        file: { name: 'a.txt', contentType: 'text/plain', base64: 'aGVsbG8=' },
      },
    })
    expect(response).toEqual({ status: 201, contentType: 'application/json', text: '{"ok":true}' })
  })

  it('cancels the in-flight request when the signal aborts', async () => {
    mocks.isTauri = true
    let complete!: (value: unknown) => void
    mocks.invokeIpc.mockReturnValue({
      id: 'ipc-42',
      result: new Promise(resolve => {
        complete = resolve
      }),
    })
    mocks.cancelIpc.mockResolvedValue(undefined)
    const { getTransport } = await loadTransport()
    const controller = new AbortController()

    const pending = getTransport().send({
      method: 'GET',
      path: '/api/documents',
      signal: controller.signal,
    })
    controller.abort()

    await vi.waitFor(() => expect(mocks.cancelIpc).toHaveBeenCalledWith('ipc-42'))

    complete({ status: 499, contentType: 'application/json', body: '{}' })
    await expect(pending).resolves.toEqual({
      status: 499,
      contentType: 'application/json',
      text: '{}',
    })
  })
})

describe('ipc transport errors', () => {
  it('maps protocol error codes to readable text and keeps the code', async () => {
    mocks.isTauri = true
    mocks.invokeIpc.mockReturnValue({
      id: 'r1',
      result: Promise.reject({ code: 'BACKEND_EXITED', message: 'backend worker is not running' }),
    })
    const { getTransport } = await loadTransport()
    await expect(getTransport().send({ method: 'GET', path: '/api/documents' })).rejects.toMatchObject({
      message: '本地服务已停止，请重新启动知返',
      code: 'BACKEND_EXITED',
    })
  })

  /**
   * 取消对上层必须是**同一件事**。浏览器走 fetch abort，拿到的是
   * `DOMException('AbortError')`；桌面走 IPC，Rust 以 `IPC_CANCELLED` 结束这次调用。
   * 两者形状不同时，上层的取消判定（`session-store.ts::isAbort`）只认前者：桌面端
   * 一次快速切换学习线程会被当成真错误写进状态（预览被清空、显示「请求已取消」）。
   *
   * 这里钉的是传输层产出的形状，不是每个调用点各加一个分支：形状对上以后，现有的
   * 取消判定不用改就认得它。断言与上面 Web 取消那条同形（`name === 'AbortError'`）。
   */
  it('reports a cancelled request in the same shape a browser abort has', async () => {
    mocks.isTauri = true
    mocks.invokeIpc.mockReturnValue({
      id: 'r1',
      result: Promise.reject({ code: 'IPC_CANCELLED', message: 'request cancelled' }),
    })
    const { getTransport } = await loadTransport()

    const error = await getTransport()
      .send({ method: 'GET', path: '/api/agent/learning-context' })
      .then(() => null, (reason: unknown) => reason)

    expect(error).toBeInstanceOf(DOMException)
    expect(error).toMatchObject({ name: 'AbortError' })
  })

  /**
   * 桌面切换后 `invokeIpc` 的真实拒绝形状：`desktop-client` 把 Go 的
   * `<CODE>: <message>` 归一成带 `code` 的 `Error`（`DesktopCommandError`），不是
   * 上面那些纯对象。两条分支必须给出同一个形状，否则真窗口里取消会被当成真失败
   * （测试用纯对象时仍然是绿的，这正是要钉的原因）。
   */
  it('reports a cancelled request carried by an Error in the same browser-abort shape', async () => {
    mocks.isTauri = true
    mocks.invokeIpc.mockReturnValue({
      id: 'r1',
      result: Promise.reject(
        Object.assign(new Error('request cancelled'), { code: 'IPC_CANCELLED' }),
      ),
    })
    const { getTransport } = await loadTransport()

    const error = await getTransport()
      .send({ method: 'GET', path: '/api/agent/learning-context' })
      .then(() => null, (reason: unknown) => reason)

    expect(error).toBeInstanceOf(DOMException)
    expect(error).toMatchObject({ name: 'AbortError' })
  })

  it('maps a protocol code carried by an Error to its readable text and keeps the code', async () => {
    mocks.isTauri = true
    mocks.invokeIpc.mockReturnValue({
      id: 'r1',
      result: Promise.reject(
        Object.assign(new Error('backend worker is not running'), { code: 'BACKEND_EXITED' }),
      ),
    })
    const { getTransport } = await loadTransport()

    await expect(getTransport().send({ method: 'GET', path: '/api/documents' })).rejects.toMatchObject({
      message: '本地服务已停止，请重新启动知返',
      code: 'BACKEND_EXITED',
    })
  })
})

/**
 * #272：首屏读请求的计数点必须是统一 transport，而不是每个页面各记一次。
 * 这里只钉两件事：读（GET）计入首批，写（POST）不计入。判定与收尾在
 * `startup-settled.test.ts`，接线的用户路径在 `AppStartupGate.settled.test.tsx`。
 */
describe('first-screen read counting', () => {
  it('counts GET requests of the startup batch and leaves writes out of it', async () => {
    const fetchMock = vi.fn().mockImplementation(
      async () => new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }),
    )
    vi.stubGlobal('fetch', fetchMock)
    // 计数与 transport 必须来自同一代模块实例（`loadTransport` 会 resetModules）。
    const { getTransport } = await loadTransport('http://127.0.0.1:18112')
    const settled = await import('./startup-settled')
    const outcomes: unknown[] = []
    settled.subscribeStartupSettled((outcome) => outcomes.push(outcome))
    settled.beginStartupSettling()

    const transport = getTransport()
    await transport.send({ method: 'POST', path: '/api/documents', json: {} })
    await transport.send({ method: 'GET', path: '/api/documents' })
    await new Promise((resolve) => setTimeout(resolve, 0))

    expect(outcomes).toEqual([{ ok: true, requests: 1 }])
  })
})

// The shell's bridge can arrive after the first request has already asked: a
// cached answer from that moment pinned the page to HTTP for the life of the
// window, while the router had already switched to the desktop gate.
it('switches to IPC once the shell appears, instead of caching the first no', async () => {
  mocks.isTauri = false
  const transport = await loadTransport('http://127.0.0.1:18071')
  expect(transport.getTransport().kind).toBe('http')

  mocks.isTauri = true
  expect(transport.getTransport().kind).toBe('ipc')
})
