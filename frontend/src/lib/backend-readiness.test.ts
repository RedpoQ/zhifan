import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * 数据请求闸门的行为：窗口已经打开、后端还没就绪时，业务请求既不能打出去
 * （那会拿到一次注定失败的网络错误），也不能悄悄丢掉。这里钉住三条：
 * 默认放行（浏览器构建没有启动门）、未就绪时暂存后就绪后发出、启动失败时
 * 用一条可执行的错误结束排队，而不是把网络错误留在界面上。
 */

beforeEach(() => {
  vi.resetModules()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.resetModules()
})

async function loadSubjects() {
  const readiness = await import('./backend-readiness')
  const transport = await import('./transport')
  return { readiness, transport }
}

function stubFetch() {
  // 每次调用一个新的 Response：同一个响应体不能被读两次。
  const fetchMock = vi.fn().mockImplementation(
    async () => new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }),
  )
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

/** 让出若干轮事件循环，证明请求在这段时间里确实没有发出去。 */
async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 0))
  await new Promise((resolve) => setTimeout(resolve, 0))
}

describe('backend readiness gate', () => {
  it('lets requests through by default so a browser build without the desktop gate is unaffected', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    expect(readiness.getBackendReadiness()).toBe('ready')

    await transport.getTransport().send({ method: 'GET', path: '/api/documents' })

    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('holds a request while the desktop gate has not reported readiness and sends it once ready', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    readiness.setBackendReadiness('pending')
    const held = transport.getTransport().send({ method: 'GET', path: '/api/documents' })

    await settle()
    expect(fetchMock).not.toHaveBeenCalled()

    readiness.setBackendReadiness('ready')

    await expect(held).resolves.toMatchObject({ status: 200 })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('sends held requests in the order they were issued', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    readiness.setBackendReadiness('pending')
    const first = transport.getTransport().send({ method: 'GET', path: '/api/first' })
    const second = transport.getTransport().send({ method: 'GET', path: '/api/second' })

    await settle()
    expect(fetchMock).not.toHaveBeenCalled()

    readiness.setBackendReadiness('ready')
    await Promise.all([first, second])

    expect(fetchMock.mock.calls.map((call) => String(call[0]))).toEqual([
      expect.stringContaining('/api/first'),
      expect.stringContaining('/api/second'),
    ])
  })

  it('ends the queue with one actionable error when startup fails, without touching the network', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    readiness.setBackendReadiness('pending')
    const held = transport.getTransport().send({ method: 'GET', path: '/api/documents' })

    await settle()
    readiness.setBackendReadiness('failed')

    await expect(held).rejects.toThrow(/本地服务未能就绪/)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('rejects requests issued after a known startup failure instead of attempting them', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    readiness.setBackendReadiness('failed')

    await expect(
      transport.getTransport().send({ method: 'POST', path: '/api/documents', json: {} }),
    ).rejects.toThrow(/本地服务未能就绪/)
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('drops a held request whose caller aborts while waiting', async () => {
    const fetchMock = stubFetch()
    const { readiness, transport } = await loadSubjects()

    readiness.setBackendReadiness('pending')
    const controller = new AbortController()
    const held = transport
      .getTransport()
      .send({ method: 'GET', path: '/api/documents', signal: controller.signal })

    await settle()
    controller.abort()

    await expect(held).rejects.toThrow(/请求已取消/)
    expect(fetchMock).not.toHaveBeenCalled()
  })
})
