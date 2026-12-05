import { afterEach, describe, expect, it, vi } from 'vitest'

/**
 * 开发后端开关的契约：设了 `VITE_DEV_BACKEND_URL` 就走 HTTP，没设就保持原样。
 *
 * 这里不伪造 `window.__TAURI__`：架构门禁 G9 规定只有 `lib/desktop-api.ts` 能碰
 * Tauri（测试文件也算）。因此"窗口里不再向 Rust 要后端状态"这条由真实运行验证
 * （docs/DEVELOPMENT_ENVIRONMENT.md 的实测表），单测只钉住可观察的接缝：地址解析、
 * 传输选择、健康探测的端口。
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

  it('API_BASE_URL 跟随开发后端，否则接口会打到别处', async () => {
    const { transport } = await loadModules('http://127.0.0.1:8123')
    expect(transport.API_BASE_URL).toBe('http://127.0.0.1:8123')
  })

  it('后端状态从开发后端的 /health 读，而不是假装成桌面托管', async () => {
    const { api } = await loadModules('http://127.0.0.1:8123')
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(new Response('{"status":"ok"}', { status: 200 }))
    try {
      const status = await api.getBackendStatus()
      expect(fetchSpy).toHaveBeenCalledWith(
        'http://127.0.0.1:8123/health',
        expect.objectContaining({ signal: expect.anything() }),
      )
      expect(status.healthy).toBe(true)
      expect(status.port).toBe(8123)
      // 开发后端不归窗口管：没有子进程，也没有"桌面控制"的事实。
      expect(status.controlled_by_desktop).toBe(false)
      expect(status.has_child).toBe(false)
    } finally {
      fetchSpy.mockRestore()
    }
  })
})
