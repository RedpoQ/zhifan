import { afterEach, describe, expect, it } from 'vitest'

import {
  DesktopCommandError,
  DesktopMessageError,
  check_backend_health,
  get_backend_status,
  get_diagnostic_log_info,
  ipc_cancel,
  ipc_send,
  record_frontend_settled,
  record_frontend_workspace_visible,
  set_window_title,
} from './index'

/**
 * 契约门禁：`desktop-client` 的命令名 → MyGo 绑定 → 失败语义。
 *
 * `desktop-api.ts` 调 `invoke('ipc_send', { id, request })`；这个客户端必须到达
 * Go 的 `Desktop.IpcSend`，并把 Go 的 `<CODE>: <message>` 文本还原成
 * `{ code, message }`。两份表（命令名、失败码）都不靠注释保护，改动必须让这里失败。
 *
 * 页面侧的 `window.mygo` 由本文件的桩替代：真正的跨进程调用由
 * `desktop/scripts/smoke-windows.ps1` 在真实窗口里验证。
 */

type Call = { method: string; args: unknown[] }

function installShell(handler?: (call: Call) => Promise<unknown>): Call[] {
  const calls: Call[] = []
  // MyGo defines `mygo` with `Object.defineProperty(globalThis, "mygo", …)` before
  // the page's first script runs, and `mygo-runtime`'s `isMyGo()` reads exactly
  // that slot. Defining it the same way keeps this stub on the same path as the
  // real injection, and leaves the field out of the type system of a page that
  // is not in a MyGo window.
  Object.defineProperty(globalThis, 'mygo', {
    configurable: true,
    writable: true,
    value: {
      call: <T,>(method: string, ...args: unknown[]): Promise<T> => {
        const call = { method, args }
        calls.push(call)
        const answer = handler ? handler(call) : Promise.resolve(undefined)
        return answer as Promise<T>
      },
      callWith: <T,>(method: string, args: unknown[]): Promise<T> => {
        calls.push({ method, args })
        return (handler ? handler({ method, args }) : Promise.resolve(undefined)) as Promise<T>
      },
    },
  })
  return calls
}

afterEach(() => {
  Reflect.deleteProperty(globalThis, 'mygo')
})

describe('desktop-client', () => {
  it('routes every command name to its MyGo binding', async () => {
    const calls = installShell()
    const request = { method: 'GET', path: '/api/health' } as const

    await ipc_send({ id: 'call-1', request })
    await ipc_cancel({ id: 'call-1' })
    await check_backend_health({ port: 8010 })
    await get_diagnostic_log_info()
    await record_frontend_workspace_visible()
    await record_frontend_settled({ ok: false, requests: 7 })
    await set_window_title({ title: '知返' })

    expect(calls).toEqual([
      { method: 'Desktop.IpcSend', args: ['call-1', request] },
      { method: 'Desktop.IpcCancel', args: ['call-1'] },
      { method: 'Desktop.CheckBackendHealth', args: [8010] },
      { method: 'Desktop.GetDiagnosticLogInfo', args: [] },
      { method: 'Desktop.RecordFrontendWorkspaceVisible', args: [] },
      { method: 'Desktop.RecordFrontendSettled', args: [false, 7] },
      { method: 'Desktop.SetWindowTitle', args: ['知返'] },
    ])
  })

  it('splits a coded Go failure into code and message', async () => {
    installShell(() => Promise.reject(new Error('NOT_IMPLEMENTED: ipc_send is not implemented yet (owned by M2)')))

    const failure = await ipc_send({ id: 'call-1', request: { method: 'GET', path: '/' } }).catch(
      (error: unknown) => error,
    )

    expect(failure).toBeInstanceOf(DesktopCommandError)
    expect((failure as DesktopCommandError).code).toBe('NOT_IMPLEMENTED')
    expect((failure as DesktopCommandError).message).toBe('ipc_send is not implemented yet (owned by M2)')
  })

  it('keeps an uncoded failure of a coded command as DESKTOP_INTERNAL', async () => {
    installShell(() => Promise.reject(new Error('the window went away')))

    const failure = await ipc_send({ id: 'call-1', request: { method: 'GET', path: '/' } }).catch(
      (error: unknown) => error,
    )

    expect((failure as DesktopCommandError).code).toBe('DESKTOP_INTERNAL')
    expect((failure as DesktopCommandError).message).toBe('the window went away')
  })

  /**
   * The protocol set of `docs/MYGO_HOST_CONTRACT.md` §5.4, as
   * `desktop/internal/ipc/ipc.go` names it. A code missing from the client's
   * table is folded into `DESKTOP_INTERNAL`, which would hide a cancellation
   * from the abort path and a timeout from the retry path.
   */
  it.each([
    ['IPC_CANCELLED', 'request cancelled'],
    ['IPC_TIMEOUT', 'the call outlived its budget'],
    ['IPC_TOO_LARGE', 'frame above its ceiling'],
    ['IPC_INVALID_PATH', 'not an /api/ path'],
    ['IPC_INVALID_FRAME', 'a frame the host could not decode'],
    ['IPC_INTERNAL', 'a protocol-layer failure'],
    ['BACKEND_EXITED', 'backend worker is not running'],
    ['BACKEND_START_FAILED', 'the worker never reported ready'],
  ])('keeps the protocol code %s out of DESKTOP_INTERNAL', async (code, message) => {
    installShell(() => Promise.reject(new Error(`${code}: ${message}`)))

    const failure = await ipc_send({ id: 'call-1', request: { method: 'GET', path: '/' } }).catch(
      (error: unknown) => error,
    )

    expect(failure).toBeInstanceOf(DesktopCommandError)
    expect((failure as DesktopCommandError).code).toBe(code)
    expect((failure as DesktopCommandError).message).toBe(message)
  })

  it('cancels without a failure of its own, and the withdrawn call keeps IPC_CANCELLED', async () => {
    const calls = installShell((call) =>
      call.method === 'Desktop.IpcSend'
        ? Promise.reject(new Error('IPC_CANCELLED: request cancelled'))
        : Promise.resolve(undefined),
    )

    const sending = ipc_send({ id: 'call-2', request: { method: 'GET', path: '/api/health' } }).catch(
      (error: unknown) => error,
    )
    await expect(ipc_cancel({ id: 'call-2' })).resolves.toBeUndefined()

    const failure = await sending
    expect((failure as DesktopCommandError).code).toBe('IPC_CANCELLED')
    expect(calls.map((call) => call.method)).toEqual(['Desktop.IpcSend', 'Desktop.IpcCancel'])
  })

  it('rejects a messaged command with its text, not a code', async () => {
    installShell(() => Promise.reject(new Error('无法连接到本地后端服务')))

    const failure = await get_backend_status().catch((error: unknown) => error)

    expect(failure).toBeInstanceOf(DesktopMessageError)
    expect(failure).not.toBeInstanceOf(DesktopCommandError)
    expect((failure as DesktopMessageError).message).toBe('无法连接到本地后端服务')
  })

  it('rejects with DESKTOP_UNAVAILABLE and keeps the diagnostic markers fail-open outside a shell', async () => {
    const failure = await ipc_send({ id: 'call-1', request: { method: 'GET', path: '/' } }).catch(
      (error: unknown) => error,
    )
    expect((failure as DesktopCommandError).code).toBe('DESKTOP_UNAVAILABLE')
    await expect(get_backend_status()).rejects.toBeInstanceOf(DesktopMessageError)

    await expect(get_diagnostic_log_info()).resolves.toBeNull()
    await expect(record_frontend_workspace_visible()).resolves.toBeUndefined()
    await expect(record_frontend_settled({ ok: true, requests: 0 })).resolves.toBeUndefined()
    await expect(set_window_title({ title: '知返' })).resolves.toBeUndefined()
  })

  it('never rejects on a fail-open command, even when the shell fails', async () => {
    installShell(() => Promise.reject(new Error('DESKTOP_INTERNAL: no window made this call')))

    await expect(record_frontend_workspace_visible()).resolves.toBeUndefined()
  })
})
