/**
 * The MyGo host's desktop commands, named and typed like the Tauri commands in
 * `../desktop-api.ts`.
 *
 * This module is the seam the migration replaces: `desktop-api.ts` calls
 * `invoke<T>('ipc_send', { id, request })` and this client calls the same command
 * name through a typed MyGo binding. Command names, argument objects, results and
 * the shape of a failure are the ones `docs/MYGO_HOST_CONTRACT.md` §5 records, so
 * swapping the transport changes one file.
 *
 * `./mygo.ts` is generated (`go tool mygo generate`, from `desktop/mygo.json`'s
 * `bindings`) from `desktop/service*.go` and `desktop/types.go`; the generator is
 * the only authority over that file and the working tree keeps its output
 * byte-for-byte. This file is hand-written and carries the three things a
 * generator cannot know: the command names the frontend already uses, the
 * per-command failure shape, and the fail-open behaviour of the diagnostic
 * markers.
 *
 * MyGo's own binding key is `Desktop.<PascalMethod>` (`Desktop.IpcSend`); §5.1 of
 * the contract fixes the key the *frontend* calls, and that is the name this
 * module exports. The mapping happens here, once.
 *
 * Nothing here imports the Tauri API: the desktop shell of this build is MyGo,
 * and `desktop-api.ts` stays the only module that may touch Tauri (gate G9).
 */
import { Desktop } from './mygo'
import type {
  BackendStatus,
  DiagnosticLogInfo,
  GeneratedHtmlPreview,
  IpcRequestPayload,
  IpcResult,
} from './mygo'
import { isMyGo } from 'mygo-runtime'

export type {
  BackendStatus,
  BackendStatusPhase,
  DiagnosticLogFile,
  DiagnosticLogInfo,
  GeneratedHtmlPreview,
  IpcBodyEncoding,
  IpcFilePayload,
  IpcFormPayload,
  IpcMethod,
  IpcRequestPayload,
  IpcResult,
} from './mygo'

/**
 * The failure codes of the two commands whose failure is a structured object.
 *
 * The `EXPLAINER_*` set is `GeneratedHtmlPreviewErrorCode` of
 * `desktop-api.ts`, produced by the shell's preview hand-off. `NOT_IMPLEMENTED`
 * marks an ability a later milestone owns. `DESKTOP_INTERNAL` is any other
 * shell failure. `DESKTOP_UNAVAILABLE` is produced here when the page has no
 * shell at all — the same situation `desktop-api.ts` reports in a browser build.
 *
 * The `IPC_*` set and `BACKEND_EXITED`/`BACKEND_START_FAILED` are the closed
 * protocol set `docs/MYGO_HOST_CONTRACT.md` §5.4 names, and the Go side emits
 * every one of them verbatim (`desktop/internal/ipc/ipc.go`,
 * `desktop/errors.go`). They are listed here because a code this module does not
 * know is folded into `DESKTOP_INTERNAL`, which would hide a cancellation or a
 * timeout from the caller that branches on it.
 */
export type DesktopErrorCode =
  | 'NOT_IMPLEMENTED'
  | 'DESKTOP_INTERNAL'
  | 'DESKTOP_UNAVAILABLE'
  | 'EXPLAINER_HTML_EMPTY'
  | 'EXPLAINER_HTML_TOO_LARGE'
  | 'EXPLAINER_HTML_NOT_GENERATED'
  | 'EXPLAINER_PREVIEW_UNAVAILABLE'
  // The protocol's codes, as `internal/ipc` names them.
  | 'IPC_CANCELLED'
  | 'IPC_TIMEOUT'
  | 'IPC_TOO_LARGE'
  | 'IPC_INVALID_PATH'
  | 'IPC_INVALID_FRAME'
  | 'IPC_INTERNAL'
  | 'BACKEND_EXITED'
  | 'BACKEND_START_FAILED'

const KNOWN_CODES: ReadonlySet<string> = new Set<DesktopErrorCode>([
  'NOT_IMPLEMENTED',
  'DESKTOP_INTERNAL',
  'DESKTOP_UNAVAILABLE',
  'EXPLAINER_HTML_EMPTY',
  'EXPLAINER_HTML_TOO_LARGE',
  'EXPLAINER_HTML_NOT_GENERATED',
  'EXPLAINER_PREVIEW_UNAVAILABLE',
  'IPC_CANCELLED',
  'IPC_TIMEOUT',
  'IPC_TOO_LARGE',
  'IPC_INVALID_PATH',
  'IPC_INVALID_FRAME',
  'IPC_INTERNAL',
  'BACKEND_EXITED',
  'BACKEND_START_FAILED',
])

/**
 * A failed command whose failure is a structured object.
 *
 * `code` is stable, `message` is bounded and path-free on the Go side, so a
 * caller may show the message and branch on the code.
 */
export class DesktopCommandError extends Error {
  readonly code: DesktopErrorCode

  constructor(code: DesktopErrorCode, message: string) {
    super(message)
    this.name = 'DesktopCommandError'
    this.code = code
  }
}

/**
 * A failed command whose failure is a message: `start_backend`,
 * `stop_backend`, `get_backend_status`, `check_backend_health`,
 * `get_diagnostic_log_info`, `clear_diagnostic_logs`, `set_window_title`
 * (`docs/MYGO_HOST_CONTRACT.md` §5.4). The Tauri commands reject with a bare
 * string, which `transport.ts` turns into an `Error`; this keeps that shape.
 */
export class DesktopMessageError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'DesktopMessageError'
  }
}

/** Reports whether this page has a MyGo desktop shell. */
export function isDesktopShell(): boolean {
  return isMyGo()
}

function textOf(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

/**
 * Turns a rejection of a coded command into a {@link DesktopCommandError}.
 *
 * A Go method reports a coded failure as the text `<CODE>: <message>` (see
 * `desktop/errors.go`); anything else is a shell failure with its own text.
 */
function toCommandError(error: unknown): DesktopCommandError {
  if (error instanceof DesktopCommandError) return error
  const text = textOf(error)
  const coded = /^([A-Z][A-Z0-9_]+): ([\s\S]*)$/.exec(text)
  if (coded !== null && KNOWN_CODES.has(coded[1])) {
    return new DesktopCommandError(coded[1] as DesktopErrorCode, coded[2])
  }
  return new DesktopCommandError('DESKTOP_INTERNAL', text)
}

/** Runs a coded command, normalizing its failure. Requiring a shell first. */
function callCoded<T>(run: () => Promise<T>): Promise<T> {
  if (!isMyGo()) {
    return Promise.reject(
      new DesktopCommandError('DESKTOP_UNAVAILABLE', '仅桌面模式可用：当前页面没有桌面宿主。'),
    )
  }
  return run().catch((error: unknown) => {
    throw toCommandError(error)
  })
}

/** Runs a messaged command, normalizing its failure. Requiring a shell first. */
function callText<T>(run: () => Promise<T>): Promise<T> {
  if (!isMyGo()) {
    return Promise.reject(new DesktopMessageError('仅桌面模式可用：当前页面没有桌面宿主。'))
  }
  return run().catch((error: unknown) => {
    throw new DesktopMessageError(textOf(error))
  })
}

/** Runs a fail-open command: outside a shell it resolves, as `desktop-api.ts` does. */
async function callFailOpen(run: () => Promise<void>): Promise<void> {
  if (!isMyGo()) return
  try {
    await run()
  } catch {
    // The markers are diagnostic only; a missing shell is not an error.
  }
}

/** Tauri `ipc_send({ id, request })`. */
export function ipc_send(params: { id: string; request: IpcRequestPayload }): Promise<IpcResult> {
  return callCoded(() => Desktop.ipcSend(params.id, params.request))
}

/**
 * Tauri `ipc_cancel({ id })`. M2 must make this command never fail.
 *
 * A cancelled call does not fail here either: it resolves on the Go side, and the
 * `ipc_send` frame it withdrew rejects with `IPC_CANCELLED`, which keeps its code
 * through {@link toCommandError} instead of becoming `DESKTOP_INTERNAL`.
 */
export function ipc_cancel(params: { id: string }): Promise<void> {
  return callText(() => Desktop.ipcCancel(params.id))
}

/** Tauri `start_backend()`. */
export function start_backend(): Promise<string> {
  return callText(() => Desktop.startBackend())
}

/** Tauri `stop_backend()`. */
export function stop_backend(): Promise<string> {
  return callText(() => Desktop.stopBackend())
}

/** Tauri `get_backend_status()`. */
export function get_backend_status(): Promise<BackendStatus> {
  return callText(() => Desktop.getBackendStatus())
}

/** Tauri `check_backend_health({ port })`. The port is ignored, as in Rust. */
export function check_backend_health(params: { port: number }): Promise<boolean> {
  return callText(() => Desktop.checkBackendHealth(params.port))
}

/**
 * Tauri `get_diagnostic_log_info()`.
 *
 * Resolves `null` outside a shell, exactly as `desktop-api.ts` does: a page with
 * no application log directory must not guess one.
 */
export async function get_diagnostic_log_info(): Promise<DiagnosticLogInfo | null> {
  if (!isMyGo()) return null
  return callText(() => Desktop.getDiagnosticLogInfo())
}

/** Tauri `clear_diagnostic_logs()`. */
export function clear_diagnostic_logs(): Promise<number> {
  return callText(() => Desktop.clearDiagnosticLogs())
}

/** Tauri `record_frontend_workspace_visible()`. Carries no payload; fail-open. */
export function record_frontend_workspace_visible(): Promise<void> {
  return callFailOpen(() => Desktop.recordFrontendWorkspaceVisible())
}

/**
 * Tauri `record_frontend_settled({ ok, requests })`.
 *
 * `ok=false` with `requests=0` is a shell that never reported ready, which is a
 * different failure from a read that failed. Fail-open.
 */
export function record_frontend_settled(params: { ok: boolean; requests: number }): Promise<void> {
  return callFailOpen(() => Desktop.recordFrontendSettled(params.ok, params.requests))
}

/** Tauri `open_generated_html_preview({ html })`. */
export function open_generated_html_preview(params: {
  html: string
}): Promise<GeneratedHtmlPreview> {
  return callCoded(() => Desktop.openGeneratedHtmlPreview(params.html))
}

/**
 * Set the native window title, the counterpart of `setWindowTitle(title)` in
 * `desktop-api.ts`.
 *
 * Resolves outside a shell, as the Tauri implementation returns early there.
 */
export function set_window_title(params: { title: string }): Promise<void> {
  if (!isMyGo()) return Promise.resolve()
  return callText(() => Desktop.setWindowTitle(params.title))
}
