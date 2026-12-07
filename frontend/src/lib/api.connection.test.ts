import { afterEach, expect, it, vi } from 'vitest'

async function loadApi(base?: string) {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE_URL', base ?? '')
  return import('./api')
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  vi.resetModules()
})

it.each([
  [undefined, 'http://127.0.0.1:8010'],
  ['http://127.0.0.1:18112', 'http://127.0.0.1:18112'],
  ['http://127.0.0.1:18112///', 'http://127.0.0.1:18112'],
])('uses the effective API address for network failures (%s)', async (base, address) => {
  const cause = new TypeError('Failed to fetch')
  const fetch = vi.fn().mockRejectedValue(cause)
  vi.stubGlobal('fetch', fetch)
  const { getDocuments } = await loadApi(base)
  await expect(getDocuments()).rejects.toMatchObject({
    message: `无法连接本地后端服务，请确认 ${address} 已启动。`, cause,
  })
  // 每条直连 HTTP 的请求都带上自己的上限（#511），所以 init 不再可以是 undefined。
  // 纯 GET 的请求形状也一并钉住（#538）：方法就是 GET，且**没有** body / headers。
  // 这里不用 `objectContaining`——它会把方法、body、headers 一起放过。
  const [url, init] = fetch.mock.calls[0] as [string, RequestInit]
  expect(url).toBe(`${address}/api/documents`)
  expect(init.method).toBe('GET')
  expect(init.body).toBeUndefined()
  expect(init.headers).toBeUndefined()
  expect(init.signal).toBeInstanceOf(AbortSignal)
})

it('does not expose URL credentials, private paths, queries or fragments in guidance', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
  const { getDocuments } = await loadApi('https://alice:secret@example.test:18112/private-token?key=secret#secret')
  await expect(getDocuments()).rejects.toMatchObject({
    message: '无法连接本地后端服务，请确认 https://example.test:18112 已启动。',
  })
})

it('does not echo malformed configuration', async () => {
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')))
  const { getDocuments } = await loadApi('http://alice:secret@[invalid')
  await expect(getDocuments()).rejects.toMatchObject({
    message: '无法连接本地后端服务，请确认后端服务已启动。',
  })
})

it.each([404, 500])('keeps HTTP %s errors distinct from network failures', async status => {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: { code: 'HTTP_FAILURE', message: '业务请求失败' } }), { status })))
  const { getDocuments } = await loadApi('http://127.0.0.1:18112')
  await expect(getDocuments()).rejects.toMatchObject({ message: '业务请求失败' })
})

it('does not reclassify cancellation as backend disconnection', async () => {
  const cause = new DOMException('cancelled', 'AbortError')
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(cause))
  const { getDocuments } = await loadApi()
  await expect(getDocuments()).rejects.toBe(cause)
})
