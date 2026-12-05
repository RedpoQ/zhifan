/**
 * Tauri-facing desktop shell API.
 *
 * This is the only module allowed to touch the Tauri API (architecture gate G9).
 * It owns desktop-mode detection, the Tauri command wrappers and backend process
 * lifecycle. Business calls to `/api/desktop/*` live in `desktop-config-api.ts`
 * and are re-exported here so existing import paths keep working.
 */

export * from './desktop-config-api'

import { DEV_BACKEND_ORIGIN, devBackendPort, usesDevBackend } from './dev-backend'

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
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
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
  if (usesDevBackend) {
    // 后端由开发进程托管（uvicorn --reload）；窗口无权也不该拉起第二个。
    return `由开发后端托管：${DEV_BACKEND_ORIGIN}`
  }
  if (isTauri) {
    return invoke<string>('start_backend')
  }
  throw new Error('启动后端仅在桌面模式下可用')
}

export async function getBackendStatus(): Promise<BackendStatus> {
  if (isTauri && !usesDevBackend) {
    return invoke<BackendStatus>('get_backend_status')
  }

  const port = devBackendPort()
  const healthy = await checkBackendHealth(port)
  return {
    running: healthy,
    healthy,
    has_child: false,
    controlled_by_desktop: false,
    port,
    port_in_use: healthy,
    status: healthy ? 'running' : 'stopped',
    message: healthy ? '后端服务运行中' : '后端未运行',
    recent_logs: [],
    last_error: null,
    last_health_error: healthy ? null : `无法连接到 http://127.0.0.1:${port}/health`,
    last_exit_code: null,
    command: null,
    cwd: null,
  }
}

/**
 * One persisted diagnostic file. `name` is a bare file name, never a path.
 */
export interface DiagnosticLogFile {
  name: string
  bytes: number
}

/**
 * Read-only view of the bounded desktop diagnostic log lifecycle.
 *
 * `directory` is Tauri's application log directory (an absolute local path), so
 * it is support data: show it locally, do not upload it.
 */
export interface DiagnosticLogInfo {
  directory: string
  file_name: string
  max_file_bytes: number
  max_rotated_files: number
  max_total_bytes: number
  files: DiagnosticLogFile[]
  total_bytes: number
}

/**
 * Read where the persisted diagnostic log lives and how much is retained.
 *
 * Returns `null` outside desktop mode: a browser build has no application log
 * directory and must not guess one.
 */
export async function getDiagnosticLogInfo(): Promise<DiagnosticLogInfo | null> {
  if (!isTauri) return null
  return invoke<DiagnosticLogInfo>('get_diagnostic_log_info')
}

/**
 * Delete the persisted diagnostic log files (desktop only).
 *
 * Returns the number of removed files. Only this app's own log files are
 * touched; anything else in the log directory is left alone.
 */
export async function clearDiagnosticLogs(): Promise<number> {
  if (!isTauri) {
    throw new Error('清除诊断日志仅在桌面模式下可用')
  }
  return invoke<number>('clear_diagnostic_logs')
}

/**
 * Record the static `frontend.workspace_visible` diagnostic event.
 *
 * Callers use `lib/workspace-visible` (`recordWorkspaceVisibleOnce`), which fires it
 * from the desktop workspace frame's first commit (#493): the event means "the shell
 * frame rendered its first frame", not "the data is settled" and not "the backend is
 * ready" — a warm start can have the backend ready before that first frame.
 *
 * Read-only and fail-open: it carries no payload (no timing, no path, no user
 * data), and a missing shell in a browser build is not an error. See
 * `docs/DIAGNOSTIC_LOGS.md` §7.
 */
export async function recordWorkspaceVisible(): Promise<void> {
  if (!isTauri) return
  await invoke<void>('record_frontend_workspace_visible').catch(() => undefined)
}

/**
 * Record the static `frontend.settled` diagnostic event once the first screen's
 * data batch has settled (#272).
 *
 * `frontend.workspace_visible` marks the shell; this marks the first screen's
 * data actually being on screen. Read-only and fail-open: the payload is a
 * result flag plus a request count — no timing, no path, no user data.
 *
 * `ok=false` is still a settled state (`requests=0` means the desktop shell
 * never reported ready), so a failed start lands in the metric instead of
 * silently missing from it. See `docs/DIAGNOSTIC_LOGS.md` §7.
 */
export async function recordFrontendSettled(outcome: {
  ok: boolean
  requests: number
}): Promise<void> {
  if (!isTauri) return
  await invoke<void>('record_frontend_settled', {
    ok: outcome.ok,
    requests: outcome.requests,
  }).catch(() => undefined)
}

/**
 * One generated HTML preview that the desktop shell wrote and handed to the OS.
 *
 * `fileName` is the shell's own content-addressed name inside the application
 * cache. The absolute path stays in Rust: the page has no use for it, and not
 * sending it keeps local paths out of the UI.
 */
export interface GeneratedHtmlPreview {
  fileName: string
  bytes: number
}

/**
 * Stable failure codes for {@link openGeneratedHtmlPreview}.
 *
 * The four `EXPLAINER_*` codes come from `explainer_artifact::ArtifactError` in
 * `src-tauri/src/explainer_artifact.rs`; `DESKTOP_UNAVAILABLE` is produced here
 * when the build has no Tauri shell at all (browser/dev mode).
 */
export type GeneratedHtmlPreviewErrorCode =
  | 'EXPLAINER_HTML_EMPTY'
  | 'EXPLAINER_HTML_TOO_LARGE'
  | 'EXPLAINER_HTML_NOT_GENERATED'
  | 'EXPLAINER_PREVIEW_UNAVAILABLE'
  | 'DESKTOP_UNAVAILABLE'

const PREVIEW_ERROR_CODES: readonly GeneratedHtmlPreviewErrorCode[] = [
  'EXPLAINER_HTML_EMPTY',
  'EXPLAINER_HTML_TOO_LARGE',
  'EXPLAINER_HTML_NOT_GENERATED',
  'EXPLAINER_PREVIEW_UNAVAILABLE',
  'DESKTOP_UNAVAILABLE',
]

/** Bounded failure raised by {@link openGeneratedHtmlPreview}. */
export class GeneratedHtmlPreviewFailure extends Error {
  readonly code: GeneratedHtmlPreviewErrorCode

  constructor(code: GeneratedHtmlPreviewErrorCode, message: string) {
    super(message)
    this.name = 'GeneratedHtmlPreviewFailure'
    this.code = code
  }
}

/**
 * Byte cap mirrored from `explainer_artifact::MAX_ARTIFACT_BYTES` in the Rust
 * shell (4 MiB). Rust remains the authority; this constant only lets a caller
 * skip a pointless round trip for an obviously oversized document.
 */
export const MAX_GENERATED_HTML_BYTES = 4 * 1024 * 1024

/**
 * Whether this build can hand a generated HTML document to the OS browser.
 * `false` in a browser build, which has no shell and no application cache.
 */
export function canOpenGeneratedHtmlPreview(): boolean {
  return isTauri
}

function isPreviewErrorCode(value: unknown): value is GeneratedHtmlPreviewErrorCode {
  return (
    typeof value === 'string' &&
    PREVIEW_ERROR_CODES.includes(value as GeneratedHtmlPreviewErrorCode)
  )
}

function toPreviewFailure(error: unknown): GeneratedHtmlPreviewFailure {
  // The command rejects with its serialized `{ code, message }` payload; the
  // message is already bounded and path-free on the Rust side.
  if (typeof error === 'object' && error !== null) {
    const payload = error as { code?: unknown; message?: unknown }
    if (isPreviewErrorCode(payload.code) && typeof payload.message === 'string') {
      return new GeneratedHtmlPreviewFailure(payload.code, payload.message)
    }
  }
  return new GeneratedHtmlPreviewFailure(
    'EXPLAINER_PREVIEW_UNAVAILABLE',
    '无法在默认浏览器中打开图解预览。',
  )
}

/**
 * Write one generated HTML document to the app cache and open it in the system
 * default browser.
 *
 * The renderer sends the HTML **text only**: there is no path, URL or file name
 * argument, so this can never be used as a generic opener. The shell picks the
 * location (`app_cache_dir()/explainer-preview`), derives the file name from the
 * content digest, bounds the file (4 MiB) and retention (8 previews), refuses
 * active-content markers, and re-validates the path before the OS hand-off.
 *
 * Callers that also work in a browser build must go through
 * `lib/explainer-export.ts` instead of branching on `isTauri` themselves.
 */
export async function openGeneratedHtmlPreview(html: string): Promise<GeneratedHtmlPreview> {
  if (!isTauri) {
    throw new GeneratedHtmlPreviewFailure(
      'DESKTOP_UNAVAILABLE',
      '仅桌面模式可在默认浏览器中打开图解预览。',
    )
  }
  try {
    return await invoke<GeneratedHtmlPreview>('open_generated_html_preview', { html })
  } catch (error) {
    throw toPreviewFailure(error)
  }
}

/**
 * Process-health probe. It is not a business request: `/health` is outside the
 * `/api/` namespace owned by Transport, so the browser fallback keeps its direct
 * fetch. In desktop mode the Tauri command handles it.
 */
export async function checkBackendHealth(port: number = 8010): Promise<boolean> {
  if (isTauri && !usesDevBackend) {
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
