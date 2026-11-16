/**
 * Tauri-facing desktop shell API.
 *
 * This is the only module allowed to touch the Tauri API (architecture gate G9).
 * It owns desktop-mode detection, the Tauri command wrappers and backend process
 * lifecycle. Business calls to `/api/desktop/*` live in `desktop-config-api.ts`
 * and are re-exported here so existing import paths keep working.
 */

export * from './desktop-config-api'

export const isTauri = typeof window !== 'undefined' && '__TAURI__' in window

export interface BackendStatus {
  running: boolean
  healthy: boolean
  has_child: boolean
  controlled_by_desktop: boolean
  port: number
  port_in_use: boolean
  status: 'running' | 'starting' | 'stopped' | 'error'
  message: string | null
  recent_logs: string[]
  last_error: string | null
  last_health_error: string | null
  last_exit_code: number | null
  command: string | null
  cwd: string | null
}

export interface IpcFilePayload {
  name: string
  contentType: string
  base64: string
}

export interface IpcRequestPayload {
  method: 'GET' | 'POST' | 'PUT' | 'DELETE'
  path: string
  query?: Record<string, string>
  json?: unknown
  form?: { fields?: Record<string, string>; file?: IpcFilePayload }
  timeoutMs?: number
}

export interface IpcResult {
  status: number
  contentType: string
  body: string
  encoding?: 'base64'
}

export interface IpcCall {
  id: string
  result: Promise<IpcResult>
}

async function invoke<T>(cmd: string, args?: Record<string, unknown>): Promise<T> {
  if (!isTauri) {
    throw new Error('Not running in Tauri environment')
  }

  const { invoke: tauriInvoke } = await import('@tauri-apps/api/core' as string)
  return tauriInvoke(cmd, args)
}

function createRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `ipc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

/**
 * Send one business request through Rust.
 *
 * Tauri command contract: `ipc_send({ id, request })` where `id` is the
 * correlation key used by `ipc_cancel({ id })`. The id is generated here so the
 * caller can cancel before the response arrives.
 */
export function invokeIpc(request: IpcRequestPayload): IpcCall {
  const id = createRequestId()
  return { id, result: invoke<IpcResult>('ipc_send', { id, request }) }
}

export function cancelIpc(id: string): Promise<void> {
  return invoke<void>('ipc_cancel', { id })
}

/**
 * Set the native window title (desktop only).
 *
 * This stays in the Tauri transport module (architecture gate G9): the window
 * API is imported dynamically and never resolved in a browser build.
 */
export async function setWindowTitle(title: string): Promise<void> {
  if (!isTauri) return
  const { getCurrentWindow } = await import('@tauri-apps/api/window' as string)
  await getCurrentWindow().setTitle(title)
}

export async function startBackend(): Promise<string> {
  if (isTauri) {
    return invoke<string>('start_backend')
  }
  throw new Error('启动后端仅在桌面模式下可用')
}

export async function getBackendStatus(): Promise<BackendStatus> {
  if (isTauri) {
    return invoke<BackendStatus>('get_backend_status')
  }

  const healthy = await checkBackendHealth(8010)
  return {
    running: healthy,
    healthy,
    has_child: false,
    controlled_by_desktop: false,
    port: 8010,
    port_in_use: healthy,
    status: healthy ? 'running' : 'stopped',
    message: healthy ? '后端服务运行中' : '后端未运行',
    recent_logs: [],
    last_error: null,
    last_health_error: healthy ? null : '无法连接到 http://127.0.0.1:8010/health',
    last_exit_code: null,
    command: null,
    cwd: null,
  }
}

/**
 * Process-health probe. It is not a business request: `/health` is outside the
 * `/api/` namespace owned by Transport, so the browser fallback keeps its direct
 * fetch. In desktop mode the Tauri command handles it.
 */
export async function checkBackendHealth(port: number = 8010): Promise<boolean> {
  if (isTauri) {
    return invoke<boolean>('check_backend_health', { port })
  }
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), 1500)
  try {
    const response = await fetch(`http://127.0.0.1:${port}/health`, { signal: controller.signal })
    return response.ok
  } catch {
    return false
  } finally {
    clearTimeout(timer)
  }
}
