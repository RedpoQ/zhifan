import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  isTauri: false,
  invokeIpc: vi.fn(),
  cancelIpc: vi.fn(),
}))

vi.mock('./desktop-api', () => ({
  get isTauri() {
    return mocks.isTauri
  },
  invokeIpc: mocks.invokeIpc,
  cancelIpc: mocks.cancelIpc,
}))

async function loadTransport(base = '') {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE_URL', base)
  return import('./transport')
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.resetModules()
  mocks.isTauri = false
  mocks.invokeIpc.mockReset()
  mocks.cancelIpc.mockReset()
})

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

    expect(fetchMock).toHaveBeenCalledWith(
      'http://127.0.0.1:18112/api/documents?limit=5&q=a+b',
      undefined,
    )
    expect(response).toEqual({ status: 200, contentType: 'application/json', text: '{}' })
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
})
