import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { IpcRequestPayload } from './desktop-api'

/**
 * 门禁：`desktop-api.ts` 是页面唯一的壳接触面（G9），这里钉它切换宿主后的两件事。
 *
 * 1. **浏览器后备不变（B11）**：没有壳时每个入口都还是原来的行为——诊断日志返回
 *    `null`、清除日志抛中文错误、图解预览抛 `DESKTOP_UNAVAILABLE`、健康探测仍直连
 *    `http://127.0.0.1:<port>/health`。
 * 2. **桌面壳走生成客户端**：每个导出到达同名命令的 `Desktop.<Method>`，并且
 *    `IPC_CANCELLED` 这类协议码经 `desktop-client` 之后仍是它自己，不会降级成
 *    `DESKTOP_INTERNAL`（那会让取消被当成真失败写进界面）。
 *
 * 页面侧的 `window.mygo` 由本文件的桩替代；真实窗口里的同一批调用由
 * `desktop/scripts/smoke-windows.ps1` 验证。
 */

type Call = { method: string; args: unknown[] }

let calls: Call[]

function installShell(handler?: (call: Call) => Promise<unknown>): void {
  calls = []
  // MyGo 在页面第一条脚本之前用 `Object.defineProperty` 注入 `mygo`；
  // `mygo-runtime` 的 `isMyGo()` 读的就是这个槽。
  Object.defineProperty(globalThis, 'mygo', {
    configurable: true,
    writable: true,
    value: {
      call: <T,>(method: string, ...args: unknown[]): Promise<T> => {
        const call = { method, args }
        calls.push(call)
        return (handler ? handler(call) : Promise.resolve(undefined)) as Promise<T>
      },
      callWith: <T,>(method: string, args: unknown[]): Promise<T> => {
        const call = { method, args }
        calls.push(call)
        return (handler ? handler(call) : Promise.resolve(undefined)) as Promise<T>
      },
    },
  })
}

/** 每个用例一份新的模块实例：模块级状态（请求表）不能跨用例共享。 */
async function loadDesktopApi() {
  vi.resetModules()
  return import('./desktop-api')
}

async function rejection(promise: Promise<unknown>): Promise<unknown> {
  return promise.then(
    () => null,
    (error: unknown) => error,
  )
}

const request: IpcRequestPayload = { method: 'GET', path: '/api/documents' }

beforeEach(() => {
  calls = []
})

afterEach(() => {
  Reflect.deleteProperty(globalThis, 'mygo')
  vi.unstubAllGlobals()
  vi.resetModules()
})

describe('desktop-api in a browser build (B11)', () => {
  it('reports no desktop shell', async () => {
    const api = await loadDesktopApi()

    expect(api.isDesktopMode()).toBe(false)
    expect(api.canOpenGeneratedHtmlPreview()).toBe(false)
  })

  it('keeps every shell-only surface unavailable without touching a shell', async () => {
    const api = await loadDesktopApi()

    await expect(api.setWindowTitle('知返')).resolves.toBeUndefined()
    await expect(api.startBackend()).rejects.toThrow('启动后端仅在桌面模式下可用')
    await expect(api.getDiagnosticLogInfo()).resolves.toBeNull()
    await expect(api.clearDiagnosticLogs()).rejects.toThrow('清除诊断日志仅在桌面模式下可用')
    await expect(api.recordWorkspaceVisible()).resolves.toBeUndefined()
    await expect(api.recordFrontendSettled({ ok: false, requests: 0 })).resolves.toBeUndefined()

    const preview = await rejection(api.openGeneratedHtmlPreview('<p>图解</p>'))
    expect(preview).toBeInstanceOf(api.GeneratedHtmlPreviewFailure)
    expect((preview as InstanceType<typeof api.GeneratedHtmlPreviewFailure>).code).toBe(
      'DESKTOP_UNAVAILABLE',
    )

    const sent = await rejection(api.invokeIpc(request).result)
    expect(sent).toMatchObject({ name: 'DesktopCommandError', code: 'DESKTOP_UNAVAILABLE' })
  })

  it('probes /health directly and synthesizes the status from it', async () => {
    const api = await loadDesktopApi()
    const urls: string[] = []
    vi.stubGlobal('fetch', (url: string) => {
      urls.push(url)
      return Promise.resolve(new Response('{}', { status: 200 }))
    })

    await expect(api.checkBackendHealth(8011)).resolves.toBe(true)
    expect(urls).toEqual(['http://127.0.0.1:8011/health'])

    const status = await api.getBackendStatus()
    expect(status).toMatchObject({
      running: true,
      healthy: true,
      controlled_by_desktop: false,
      status: 'running',
      port: 8010,
    })
    expect(urls).toEqual([
      'http://127.0.0.1:8011/health',
      'http://127.0.0.1:8010/health',
    ])
  })
})

describe('desktop-api inside the desktop shell', () => {
  it('reports the shell and routes every export to its Desktop method', async () => {
    installShell(() =>
      Promise.resolve({
        running: true,
        healthy: true,
        has_child: true,
        controlled_by_desktop: true,
        port: 0,
        port_in_use: true,
        status: 'running',
        message: null,
        recent_logs: [],
        last_error: null,
        last_health_error: null,
        last_exit_code: null,
        command: null,
        cwd: null,
      }),
    )
    const api = await loadDesktopApi()
    expect(api.isDesktopMode()).toBe(true)
    expect(api.canOpenGeneratedHtmlPreview()).toBe(true)

    const sent = api.invokeIpc(request)
    expect(sent.id).toEqual(expect.any(String))
    await sent.result
    await api.cancelIpc(sent.id)
    await api.checkBackendHealth(8010)
    await api.getDiagnosticLogInfo()
    await api.clearDiagnosticLogs()
    await api.recordWorkspaceVisible()
    await api.recordFrontendSettled({ ok: true, requests: 3 })
    await api.setWindowTitle('知返')
    await api.startBackend()
    await api.getBackendStatus()

    expect(calls.map((call) => call.method)).toEqual([
      'Desktop.IpcSend',
      'Desktop.IpcCancel',
      'Desktop.CheckBackendHealth',
      'Desktop.GetDiagnosticLogInfo',
      'Desktop.ClearDiagnosticLogs',
      'Desktop.RecordFrontendWorkspaceVisible',
      'Desktop.RecordFrontendSettled',
      'Desktop.SetWindowTitle',
      'Desktop.StartBackend',
      'Desktop.GetBackendStatus',
    ])
    // 取消键与请求体原样到达宿主：`id` 由前端生成，宿主只按它配对。
    expect(calls[0].args).toEqual([sent.id, request])
    expect(calls[1].args).toEqual([sent.id])
    // D2：端口参数保留、由宿主忽略；前端仍照旧传它。
    expect(calls[2].args).toEqual([8010])
    expect(calls[6].args).toEqual([true, 3])
    expect(calls[7].args).toEqual(['知返'])
  })

  it('keeps IPC_CANCELLED out of DESKTOP_INTERNAL', async () => {
    installShell(() => Promise.reject(new Error('IPC_CANCELLED: request cancelled')))
    const api = await loadDesktopApi()

    const failure = await rejection(api.invokeIpc(request).result)

    expect(failure).toMatchObject({ name: 'DesktopCommandError' })
    expect((failure as { code?: string }).code).toBe('IPC_CANCELLED')
    expect((failure as { code?: string }).code).not.toBe('DESKTOP_INTERNAL')
  })

  it('turns a shell preview failure into the caller-facing failure type', async () => {
    installShell(() =>
      Promise.reject(new Error('EXPLAINER_PREVIEW_UNAVAILABLE: 没有可用的默认浏览器')),
    )
    const api = await loadDesktopApi()

    const failure = await rejection(api.openGeneratedHtmlPreview('<p>图解</p>'))

    expect(failure).toBeInstanceOf(api.GeneratedHtmlPreviewFailure)
    expect((failure as InstanceType<typeof api.GeneratedHtmlPreviewFailure>).code).toBe(
      'EXPLAINER_PREVIEW_UNAVAILABLE',
    )
    expect((failure as Error).message).toBe('没有可用的默认浏览器')
  })
})
