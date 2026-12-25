import { awaitBackendReady, getBackendReadiness } from './backend-readiness'
import { requestCancelledError } from './cancellation'
import {
  cancelIpc,
  invokeIpc,
  isDesktopMode,
  type IpcFilePayload,
  type IpcRequestPayload,
  type IpcResult,
} from './desktop-api'
import { DEV_BACKEND_ORIGIN, usesDevBackend } from './dev-backend'
import { trackStartupRead } from './startup-settled'

export type TransportRequest = {
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  path: string
  query?: Record<string, string>
  json?: unknown
  form?: { fields?: Record<string, string>; file?: File }
  signal?: AbortSignal
  timeoutMs?: number
  priority?: RequestPriority
}

export type TransportResponse = {
  status: number
  contentType: string
  text: string
}

export type Transport = {
  readonly kind: 'http' | 'ipc'
  send(req: TransportRequest): Promise<TransportResponse>
}

const DEFAULT_API_BASE_URL = 'http://127.0.0.1:8010'

// 开发后端优先：设置了 `VITE_DEV_BACKEND_URL` 时窗口直连它，否则用 VITE_API_BASE_URL。
export const API_BASE_URL = (
  DEV_BACKEND_ORIGIN || import.meta.env.VITE_API_BASE_URL || DEFAULT_API_BASE_URL
).replace(/\/+$/, '')

const UPLOAD_PATH = '/api/documents/upload'

/**
 * 调用方没声明 `timeoutMs` 时的上限。
 *
 * 与桌面 IPC 的兜底同值同义（`frontend/src-tauri/src/lib.rs::IPC_DEFAULT_TIMEOUT`、
 * `IPC_UPLOAD_TIMEOUT`）：浏览器构建里没有 Rust 那一层，直连 HTTP 的这批请求只有这里
 * 能兜底。没有它，一个永远不回话的响应会把调用方吊到进程结束（#511）。
 *
 * 它同样**不是**任何一条慢路由的预算：预算在 `request-timeouts.ts`，由调用方声明。
 */
export const HTTP_DEFAULT_TIMEOUT_MS = 60_000
export const HTTP_UPLOAD_TIMEOUT_MS = 180_000

/** 这一次请求的实际上限：调用方声明的优先，否则按路径取兜底值。 */
export function effectiveTimeoutMs(req: TransportRequest): number {
  if (req.timeoutMs !== undefined) return Math.max(1, req.timeoutMs)
  if (req.method === 'POST' && req.path === UPLOAD_PATH) return HTTP_UPLOAD_TIMEOUT_MS
  return HTTP_DEFAULT_TIMEOUT_MS
}

function backendUnreachableMessage() {
  try {
    // Show only the effective origin, never credentials or private path/query/fragment values.
    const url = new URL(API_BASE_URL, window.location.href)
    if (url.protocol === 'http:' || url.protocol === 'https:') {
      return `无法连接本地后端服务，请确认 ${url.origin} 已启动。`
    }
  } catch {
    // Invalid configuration must not be echoed into user-visible errors.
  }
  return '无法连接本地后端服务，请确认后端服务已启动。'
}

const BACKEND_UNREACHABLE_MESSAGE = backendUnreachableMessage()

function isNetworkError(error: unknown) {
  return error instanceof TypeError
}

function buildUrl(path: string, query?: Record<string, string>) {
  if (!query || Object.keys(query).length === 0) {
    return `${API_BASE_URL}${path}`
  }
  return `${API_BASE_URL}${path}?${new URLSearchParams(query).toString()}`
}

function buildInit(req: TransportRequest): RequestInit {
  const init: RequestInit = { method: req.method }
  if (req.priority) init.priority = req.priority
  if (req.json !== undefined) {
    init.headers = { 'Content-Type': 'application/json' }
    init.body = JSON.stringify(req.json)
  } else if (req.form !== undefined) {
    const formData = new FormData()
    if (req.form.file) {
      formData.append('file', req.form.file)
    }
    for (const [key, value] of Object.entries(req.form.fields ?? {})) {
      formData.append(key, value)
    }
    init.body = formData
  }
  return init
}

async function sendHttp(req: TransportRequest): Promise<TransportResponse> {
  const timeoutMs = effectiveTimeoutMs(req)
  const controller = new AbortController()
  let timedOut = false
  // 每条请求都有上限：调用方声明的、路径兜底的，或默认的 60 s。
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, timeoutMs)
  let abortHandler: (() => void) | undefined

  if (req.signal) {
    const signal = req.signal
    if (signal.aborted) {
      controller.abort(signal.reason)
    } else {
      abortHandler = () => controller.abort(signal.reason)
      signal.addEventListener('abort', abortHandler, { once: true })
    }
  }

  try {
    const response = await fetch(buildUrl(req.path, req.query), {
      ...buildInit(req),
      signal: controller.signal,
    })
    return {
      status: response.status,
      contentType: response.headers.get('content-type') ?? '',
      text: await response.text(),
    }
  } catch (error) {
    if (timedOut && error instanceof Error && error.name === 'AbortError') {
      throw new Error(`请求超时 (${timeoutMs}ms)`, { cause: error })
    }
    if (isNetworkError(error)) {
      throw new Error(BACKEND_UNREACHABLE_MESSAGE, { cause: error })
    }
    throw error
  } finally {
    clearTimeout(timer)
    if (req.signal && abortHandler) {
      req.signal.removeEventListener('abort', abortHandler)
    }
  }
}

function arrayBufferToBase64(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer)
  // Chunked conversion: String.fromCharCode(...bytes) overflows the call stack on
  // large uploads (the protocol allows up to 24 MiB after decoding).
  const chunkSize = 0x8000
  let binary = ''
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...Array.from(bytes.subarray(offset, offset + chunkSize)))
  }
  return btoa(binary)
}

async function toIpcFile(file: File): Promise<IpcFilePayload> {
  return {
    name: file.name,
    contentType: file.type || 'application/octet-stream',
    base64: arrayBufferToBase64(await file.arrayBuffer()),
  }
}

function decodeIpcBody(result: IpcResult): string {
  if (result.encoding !== 'base64') {
    return result.body
  }
  const binary = atob(result.body)
  return new TextDecoder().decode(Uint8Array.from(binary, char => char.charCodeAt(0)))
}

const IPC_ERROR_MESSAGES: Record<string, string> = {
  IPC_TIMEOUT: '本地服务响应超时，请重试',
  IPC_TOO_LARGE: '文件或请求过大，无法通过本地通道传输',
  IPC_INVALID_PATH: '请求地址不合法',
  IPC_INTERNAL: '本地服务内部错误，请重试',
  BACKEND_EXITED: '本地服务已停止，请重新启动知返',
  BACKEND_START_FAILED: '本地服务启动失败，请重试',
}

/**
 * 桌面宿主用这个码结束被 `ipc_cancel` 取消的调用（`desktop/internal/ipc`）。它不是
 * 一次失败，而是「调用方自己撤了」：这里把它翻成浏览器 abort 的同一个形状（见
 * `lib/cancellation.ts`），上层就不再需要在每个调用点分辨「这是取消吗」。
 */
const IPC_CANCELLED_CODE = 'IPC_CANCELLED'

/**
 * One failure, two carriers: `desktop-client` rejects a coded command with a
 * `DesktopCommandError` (an `Error` carrying `code`), while a caller that stubs
 * the seam may reject with the serialized `{ code, message }` object. Both carry
 * the same fields, so the mapping below reads `code`/`message` off either shape.
 */
function normalizeIpcError(error: unknown): Error {
  if (typeof error === 'string') {
    return new Error(error)
  }
  const record =
    typeof error === 'object' && error !== null
      ? (error as { code?: unknown; message?: unknown })
      : null
  if (record?.code === IPC_CANCELLED_CODE) {
    return requestCancelledError()
  }
  const code = typeof record?.code === 'string' ? record.code : undefined
  const mapped = code !== undefined ? IPC_ERROR_MESSAGES[code] : undefined
  if (error instanceof Error) {
    // A coded failure keeps its code either way; only the text is replaced, so a
    // caller that branches on `code` sees the protocol value, not the host's message.
    return mapped !== undefined ? Object.assign(new Error(mapped), { code }) : error
  }
  if (record !== null) {
    const fallbackMessage = typeof record.message === 'string' ? record.message : '桌面通信失败，请稍后重试'
    if (code !== undefined) {
      return Object.assign(new Error(mapped ?? fallbackMessage), { code })
    }
    return new Error(fallbackMessage)
  }
  return new Error(String(error))
}

async function sendIpc(req: TransportRequest): Promise<TransportResponse> {
  const payload: IpcRequestPayload = {
    method: req.method,
    path: req.path,
    ...(req.query ? { query: req.query } : {}),
    ...(req.json !== undefined ? { json: req.json } : {}),
    ...(req.timeoutMs !== undefined ? { timeoutMs: req.timeoutMs } : {}),
  }
  if (req.form) {
    payload.form = {
      ...(req.form.fields ? { fields: req.form.fields } : {}),
      ...(req.form.file ? { file: await toIpcFile(req.form.file) } : {}),
    }
  }

  const call = invokeIpc(payload)
  const onAbort = () => {
    // Best effort: Rust completes the request as IPC_CANCELLED.
    void cancelIpc(call.id).catch(() => undefined)
  }
  if (req.signal) {
    if (req.signal.aborted) {
      onAbort()
    } else {
      req.signal.addEventListener('abort', onAbort, { once: true })
    }
  }

  try {
    const result = await call.result
    return {
      status: result.status,
      contentType: result.contentType,
      text: decodeIpcBody(result),
    }
  } catch (error) {
    throw normalizeIpcError(error)
  } finally {
    req.signal?.removeEventListener('abort', onAbort)
  }
}

const httpTransport: Transport = { kind: 'http', send: sendHttp }
const ipcTransport: Transport = { kind: 'ipc', send: sendIpc }

/**
 * 业务请求先等启动门的结论，再决定发不发：未就绪时排队（不是失败），启动失败时
 * 用一条可执行错误结束。见 `backend-readiness.ts`。
 */
function gateOnBackendReadiness(base: Transport): Transport {
  return {
    kind: base.kind,
    send(req) {
      // 就绪时直接发：不额外插入一次 await，既有调用时序一字不变。只有未就绪的
      // 路径才排队，等一个结论再决定发不发。
      if (getBackendReadiness() === 'ready') return base.send(req)
      return awaitBackendReady(req.signal).then(() => base.send(req))
    },
  }
}

/**
 * 数首批读请求，供 `frontend.settled` 判定「首屏数据读完」(#272)。
 *
 * 放在统一 transport 里是唯一能一处数全的位置：首屏读请求由各页面分别在 effect
 * 里发出。只数 GET——写请求由用户操作发起，不属于首屏数据，不该推迟 settled。
 * 计数只在启动门的批次窗口内生效，settled 之后零开销直通。
 */
function trackFirstScreenReads(base: Transport): Transport {
  return {
    kind: base.kind,
    send(req) {
      if (req.method !== 'GET') return base.send(req)
      return trackStartupRead(() => base.send(req))
    },
  }
}

// 两种传输各自缓存一次。不缓存「这一次的判定结果」：壳的 bridge 可能晚于首帧
// 注入，把第一次问到的 `false` 永久固定下来，会让页面在壳里一直发 HTTP
// （#657 真机现象），而路由那边已经按注入后的答案切到了桌面启动门。
let cachedHttp: Transport | undefined
let cachedIpc: Transport | undefined

function wrap(base: Transport): Transport {
  // 计数放在就绪闸门内侧：只有真正派发出去的读请求才算首批（未就绪时排队的
  // 请求在放行的那一刻才进入计数，不会出现「计入 1 条、结束 1 条」的错配）。
  return gateOnBackendReadiness(trackFirstScreenReads(base))
}

export function getTransport(): Transport {
  // Asked on every call, not at module load: the shell's bridge is not guaranteed
  // to exist when the bundle evaluates (see `desktop-api.ts::isDesktopMode`).
  // 开发后端模式下窗口也走 HTTP：后端由 uvicorn --reload 托管，不归 shell 管。
  if (!usesDevBackend && isDesktopMode()) {
    cachedIpc ??= wrap(ipcTransport)
    return cachedIpc
  }
  cachedHttp ??= wrap(httpTransport)
  return cachedHttp
}
