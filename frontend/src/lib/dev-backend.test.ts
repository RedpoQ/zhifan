import { afterEach, describe, expect, it, vi } from 'vitest'

/**
 * 开发后端开关的契约：设了 `VITE_DEV_BACKEND_URL` 就走 HTTP，没设就保持原样。
 * 断言的是"窗口连哪里"，不是实现细节。
 */

async function loadModules(devUrl: string | undefined) {
  vi.resetModules()
  if (devUrl === undefined) {
    vi.stubEnv('VITE_DEV_BACKEND_URL', '')
  } else {
    vi.stubEnv('VITE_DEV_BACKEND_URL', devUrl)
  }
  return {
    dev: await import('./dev-backend'),
    transport: await import('./transport'),
    api: await import('./desktop-api'),
  }
}

afterEach(() => {
  vi.unstubAllEnvs()
  vi.resetModules()
})

describe('开发后端模式', () => {
  it('未设置时不启用，端口回落到 8010', async () => {
    const { dev } = await loadModules(undefined)
    expect(dev.usesDevBackend).toBe(false)
    expect(dev.DEV_BACKEND_ORIGIN).toBe('')
    expect(dev.devBackendPort()).toBe(8010)
  })

  it('设置后去掉结尾斜杠并解析端口', async () => {
    const { dev } = await loadModules('http://127.0.0.1:8010///')
    expect(dev.usesDevBackend).toBe(true)
    expect(dev.DEV_BACKEND_ORIGIN).toBe('http://127.0.0.1:8010')
    expect(dev.devBackendPort()).toBe(8010)
  })

  it('非默认端口按 URL 解析，不硬编码 8010', async () => {
    const { dev } = await loadModules('http://127.0.0.1:8123')
    expect(dev.devBackendPort()).toBe(8123)
  })

  it('API_BASE_URL 跟随开发后端，否则接口会打到 IPC 端口', async () => {
    const { transport } = await loadModules('http://127.0.0.1:8123')
    expect(transport.API_BASE_URL).toBe('http://127.0.0.1:8123')
  })
})

describe('窗口里的后端状态', () => {
  it('开发后端模式下不向 Rust 要状态，而是探 HTTP', async () => {
    const { api } = await loadModules('http://127.0.0.1:8123')
    const invoked: string[] = []
    // @ts-expect-error 测试里没有 Tauri 注入
    globalThis.__TAURI__ = {
      core: { invoke: async (cmd: string) => (invoked.push(cmd), null) },
    }
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{"status":"ok"}', { status: 200 }))
    try {
      const status = await api.getBackendStatus()
      expect(invoked).toEqual([])
      expect(fetchSpy).toHaveBeenCalledWith(
        'http://127.0.0.1:8123/health',
        expect.objectContaining({ signal: expect.anything() }),
      )
      expect(status.healthy).toBe(true)
      expect(status.port).toBe(8123)
      expect(status.controlled_by_desktop).toBe(false)
    } finally {
      fetchSpy.mockRestore()
      // @ts-expect-error 清理测试注入
      delete globalThis.__TAURI__
    }
  })
})
