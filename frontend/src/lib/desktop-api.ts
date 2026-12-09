/**
 * The desktop shell adapter: the only seam between the page and the host.
 *
 * This is the only module allowed to reach the desktop shell (architecture gate
 * G9). It owns desktop-mode detection, the command wrappers that keep their
 * historical names, and the browser fallbacks (contract B11). The transport below
 * them is `./desktop-client`, the client generated from the Go host's bindings: it
 * maps each command name to its `Desktop.<Method>` binding and normalizes a
 * failure into a coded or messaged error. Swapping the host changes that module,
 * not this one.
 *
 * Business calls to `/api/desktop/*` live in `desktop-config-api.ts` and are
 * re-exported here so existing import paths keep working.
 */

export * from './desktop-config-api'

import {
  check_backend_health,
  clear_diagnostic_logs,
  get_backend_status,
  get_diagnostic_log_info,
  ipc_cancel,
  ipc_send,
  isDesktopShell,
  open_generated_html_preview,
  record_frontend_settled,
  record_frontend_workspace_visible,
  set_window_title,
  start_backend,
  type BackendStatus,
  type DiagnosticLogFile,
  type DiagnosticLogInfo,
  type GeneratedHtmlPreview,
  type IpcFilePayload,
  type IpcRequestPayload,
  type IpcResult,
} from './desktop-client'

import { DEV_BACKEND_ORIGIN, devBackendPort, usesDevBackend } from './dev-backend'

// The command surface's types are owned by the generated client; re-exported so a
// caller never has to know that the generated file exists.
export type {
  BackendStatus,
  DiagnosticLogFile,
  DiagnosticLogInfo,
  GeneratedHtmlPreview,
  IpcFilePayload,
  IpcRequestPayload,
  IpcResult,
}

/**
 * Whether this page runs inside the desktop shell, asked at call time.
 *
 * The answer used to be a module constant (`isTauri`), on the assumption that
 * the bridge exists before the page's first script. A release build disproved
 * it: `window.mygo` was still undefined when the bundle's modules evaluated, so
 * the constant stayed `false` for the life of the page while `window.mygo.call`
 * worked from the very next tick — the page then chose its browser HTTP
 * transport inside the shell and every request failed with "无法连接本地后端服务".
 *
 * `mygo-runtime`'s `isMyGo()` reads `globalThis.mygo` when called, so a function
 * is the honest shape: a browser build (vite dev, jsdom tests) has no runtime
 * and gets `false` on every call; there is no path that hard-codes `true`.
 */
export function isDesktopMode(): boolean {
  return isDesktopShell()
}

export interface IpcCall {
  id: string
  result: Promise<IpcResult>
}

function createRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `ipc-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`
}

/**
 * Send one business request through the shell.
 *
 * Command contract: `ipc_send({ id, request })` where `id` is the correlation key
 * used by `ipc_cancel({ id })`. The id is generated here so the caller can cancel
 * before the response arrives. A cancelled call rejects with `IPC_CANCELLED`,
 * which keeps its code (`desktop-client`'s `DesktopCommandError`) rather than
 * becoming a generic internal failure.
 */
export function invokeIpc(request: IpcRequestPayload): IpcCall {
  const id = createRequestId()
  return { id, result: ipc_send({ id, request }) }
}

export function cancelIpc(id: string): Promise<void> {
  return ipc_cancel({ id })
}

/**
 * Set the native window title (desktop only).
 *
 * The shell call lives in `desktop-client` (gate G9); a browser build returns
 * without touching anything.
 */
export async function setWindowTitle(title: string): Promise<void> {
  if (!isDesktopMode()) return
  await set_window_title({ title })
}

export async function startBackend(): Promise<string> {
  if (usesDevBackend) {
    // 后端由开发进程托管（uvicorn --reload）；窗口无权也不该拉起第二个。
    return `由开发后端托管：${DEV_BACKEND_ORIGIN}`
  }
  if (isDesktopMode()) {
    return start_backend()
  }
  throw new Error('启动后端仅在桌面模式下可用')
}

export async function getBackendStatus(): Promise<BackendStatus> {
  if (isDesktopMode() && !usesDevBackend) {
    return get_backend_status()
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
 * Read where the persisted diagnostic log lives and how much is retained.
 *
 * Returns `null` outside desktop mode: a browser build has no application log
 * directory and must not guess one.
 */
export async function getDiagnosticLogInfo(): Promise<DiagnosticLogInfo | null> {
  if (!isDesktopMode()) return null
  return get_diagnostic_log_info()
}

/**
 * Delete the persisted diagnostic log files (desktop only).
 *
 * Returns the number of removed files. Only this app's own log files are
 * touched; anything else in the log directory is left alone.
 */
export async function clearDiagnosticLogs(): Promise<number> {
  if (!isDesktopMode()) {
    throw new Error('清除诊断日志仅在桌面模式下可用')
  }
  return clear_diagnostic_logs()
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
  if (!isDesktopMode()) return
  await record_frontend_workspace_visible().catch(() => undefined)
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
  if (!isDesktopMode()) return
  await record_frontend_settled({
    ok: outcome.ok,
    requests: outcome.requests,
  }).catch(() => undefined)
}

/**
 * Stable failure codes for {@link openGeneratedHtmlPreview}.
 *
 * The four `EXPLAINER_*` codes come from the host's preview hand-off
 * (`desktop/internal/preview`); `DESKTOP_UNAVAILABLE` is produced here when the
 * build has no desktop shell at all (browser/dev mode).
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
 * Byte cap mirrored from the host's preview ceiling (4 MiB). The host remains the
 * authority; this constant only lets a caller skip a pointless round trip for an
 * obviously oversized document.
 */
export const MAX_GENERATED_HTML_BYTES = 4 * 1024 * 1024

/**
 * Whether this build can hand a generated HTML document to the OS browser.
 * `false` in a browser build, which has no shell and no application cache.
 */
export function canOpenGeneratedHtmlPreview(): boolean {
  return isDesktopMode()
}

function isPreviewErrorCode(value: unknown): value is GeneratedHtmlPreviewErrorCode {
  return (
    typeof value === 'string' &&
    PREVIEW_ERROR_CODES.includes(value as GeneratedHtmlPreviewErrorCode)
  )
}

function toPreviewFailure(error: unknown): GeneratedHtmlPreviewFailure {
  // The command rejects with its serialized `{ code, message }` shape (a
  // `DesktopCommandError` from `desktop-client` carries the same fields); the
  // message is already bounded and path-free on the host side.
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
 * location (its application cache), derives the file name from the content
 * digest, bounds the file (4 MiB) and retention (8 previews), refuses
 * active-content markers, and re-validates the path before the OS hand-off.
 *
 * Callers that also work in a browser build must go through
 * `lib/explainer-export.ts` instead of branching on `isDesktopMode()` themselves.
 */
export async function openGeneratedHtmlPreview(html: string): Promise<GeneratedHtmlPreview> {
  if (!isDesktopMode()) {
    throw new GeneratedHtmlPreviewFailure(
      'DESKTOP_UNAVAILABLE',
      '仅桌面模式可在默认浏览器中打开图解预览。',
    )
  }
  try {
    return await open_generated_html_preview({ html })
  } catch (error) {
    throw toPreviewFailure(error)
  }
}

/**
 * Process-health probe. It is not a business request: `/health` is outside the
 * `/api/` namespace owned by Transport, so the browser fallback keeps its direct
 * fetch. In desktop mode the shell command handles it; the `port` argument is
 * accepted and ignored there (the desktop path speaks IPC, not TCP — contract D2).
 */
export async function checkBackendHealth(port: number = 8010): Promise<boolean> {
  if (isDesktopMode() && !usesDevBackend) {
    return check_backend_health({ port })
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
