/**
 * The Windows lane: a real window driven through its accessibility tree.
 *
 * Linux drives the app through WebKitWebDriver. Windows cannot: `msedgedriver`
 * needs a WebView2 DevTools port, and the runtime never opens one (measured
 * 2026-12-03, see docs/DESKTOP_VERIFICATION.md). What Windows does expose is the
 * UIA tree of the WebView2 host, which carries the DOM's own text, `id`,
 * `value`, `enabled` and `selected` state, plus Invoke/Value patterns.
 *
 * So this lane drives through `cua-driver`, which belongs to the machine rather
 * than to the repo: `ZHIFAN_CUA_DRIVER` names the binary, and a missing binary
 * is BLOCKED, never a silent skip.
 *
 * Two measured limits shape every caller:
 *   - Clicks reach the window in the background, as UIA patterns with no input
 *     injected (measured: focus stays on the user's app). Text input does not:
 *     the host window class ("Tauri Window") refuses background `text_input`, so
 *     the driver escalates and swaps the foreground for the keystrokes
 *     (`foreground_fallback` on by default). An untargeted `PostMessage` typing
 *     reports sent-but-unverified, which proves nothing, so a scenario types with
 *     explicit foreground delivery and records the cost.
 *   - `type_text` types at the focused element, so a caller clicks the field
 *     first. ValuePattern (`set_value`) is not used: it writes the value without
 *     the input path, which would prove less than the user's own typing.
 */

import { spawn } from 'node:child_process'
import { inflateSync } from 'node:zlib'

import { CheckFailure } from './act.mjs'

export class CuaUnavailable extends Error {
  constructor(message) {
    super(message)
    this.name = 'CuaUnavailable'
  }
}

export class CuaError extends Error {
  constructor(message, { code = null, detail = '' } = {}) {
    super(message)
    this.name = 'CuaError'
    this.code = code
    this.detail = detail
  }
}

const DEFAULT_TIMEOUT_MS = Number(process.env.ZHIFAN_CUA_TIMEOUT_MS ?? 180000)

/**
 * One session label for the whole run.
 *
 * Each `call` is its own process. Without a named session the driver's implicit
 * lease is per call, and `kill_app` then refuses with
 * `foreign_process_termination_denied`: standard mode may only terminate a
 * process it can prove it launched. Naming the session carries that proof across
 * calls.
 */
export const SESSION = process.env.ZHIFAN_CUA_SESSION ?? 'zhifan-verify'

/** The driver binary. Named by the environment so no machine path lands in the repo. */
export function resolveDriver() {
  const driver = process.env.ZHIFAN_CUA_DRIVER
  if (!driver) {
    throw new CuaUnavailable(
      'ZHIFAN_CUA_DRIVER is not set. The windows lane needs a cua-driver binary; '
        + 'point that variable at it, or treat this lane as BLOCKED on this machine.',
    )
  }
  return driver
}

function runDriver(args, { input = null, timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const driver = resolveDriver()
  return new Promise((resolve, reject) => {
    const child = spawn(driver, args, { stdio: ['pipe', 'pipe', 'pipe'] })
    const out = []
    const err = []
    let settled = false
    const timer = setTimeout(() => {
      if (settled) return
      settled = true
      child.kill()
      reject(new CuaError(`cua-driver ${args.join(' ')} timed out after ${timeoutMs}ms`, { code: 'timeout' }))
    }, timeoutMs)
    child.stdout.on('data', (chunk) => out.push(chunk))
    child.stderr.on('data', (chunk) => err.push(chunk))
    child.on('error', (error) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      // A missing binary is a machine problem, not a product failure.
      if (error.code === 'ENOENT') reject(new CuaUnavailable(`cannot execute ${driver}: ${error.message}`))
      else reject(error)
    })
    child.on('close', (code) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve({ code, stdout: Buffer.concat(out).toString('utf8'), stderr: Buffer.concat(err).toString('utf8') })
    })
    if (input !== null) child.stdin.end(input)
    else child.stdin.end()
  })
}

/**
 * The driver may print a notice before its JSON payload, so the payload is the
 * longest `{...}` run that parses. Guessing a fixed offset breaks on the next
 * release that adds a line.
 */
export function parsePayload(text) {
  const start = text.indexOf('{')
  if (start < 0) return null
  for (let end = text.lastIndexOf('}'); end > start; end = text.lastIndexOf('}', end - 1)) {
    try {
      return JSON.parse(text.slice(start, end + 1))
    } catch {
      // keep shrinking: the payload ends before this brace
    }
  }
  return null
}

/** The driver is a Windows process, so it needs a Windows path, not `/mnt/c/...`. */
export function toDriverPath(value) {
  const match = /^\/mnt\/([a-zA-Z])\/(.*)$/.exec(value)
  if (!match) return value
  return `${match[1].toUpperCase()}:\\${match[2].replace(/\//g, '\\')}`
}

/** One `call`, one process. Returns the payload; throws on a tool-level error. */
export async function call(tool, args = {}, { timeoutMs = DEFAULT_TIMEOUT_MS } = {}) {
  const { code, stdout, stderr } = await runDriver(['call', tool], {
    input: JSON.stringify(args),
    timeoutMs,
  })
  const payload = parsePayload(stdout)
  if (!payload) {
    throw new CuaError(`cua-driver call ${tool} returned no JSON payload (exit ${code})`, {
      detail: (stderr || stdout).slice(0, 800),
    })
  }
  if (payload.isError === true) {
    throw new CuaError(`cua-driver call ${tool} failed: ${payload.error ?? payload.message ?? 'unknown'}`, {
      code: payload.code ?? 'is_error',
      detail: JSON.stringify(payload).slice(0, 800),
    })
  }
  return payload
}

async function daemonState() {
  const { stdout } = await runDriver(['status'], { timeoutMs: 20000 })
  return /daemon is running/i.test(stdout)
}

/** Start the daemon if it is not up. It is per-user and exits with the session. */
export async function ensureDaemon({ timeoutMs = 30000 } = {}) {
  if (await daemonState()) return 'already-running'
  const driver = resolveDriver()
  const child = spawn(driver, ['serve'], { stdio: 'ignore', detached: true })
  child.unref()
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    await new Promise((resolve) => setTimeout(resolve, 500))
    if (await daemonState()) return 'started'
  }
  throw new CuaError(`cua-driver daemon did not start within ${timeoutMs}ms`, { code: 'no_daemon' })
}

export async function stopDaemon() {
  try {
    await runDriver(['stop'], { timeoutMs: 20000 })
  } catch {
    // stopping an already-stopped daemon is not a failure
  }
}

/**
 * Distinct byte values on the decoded scanlines.
 *
 * A blank or single-colour capture compresses to one or two values; a rendered
 * interface has many. This asks the pixels rather than trusting the file size,
 * which a flat gradient would also inflate.
 */
export function pngSignal(base64) {
  const png = Buffer.from(base64, 'base64')
  const idat = []
  let offset = 8
  while (offset + 8 <= png.length) {
    const length = png.readUInt32BE(offset)
    const type = png.toString('ascii', offset + 4, offset + 8)
    const body = png.subarray(offset + 8, offset + 8 + length)
    if (type === 'IDAT') idat.push(body)
    if (type === 'IEND') break
    offset += 12 + length
  }
  if (idat.length === 0) throw new CuaError('capture has no IDAT chunk', { code: 'bad_png' })
  const raw = inflateSync(Buffer.concat(idat))
  const seen = new Set()
  for (const byte of raw) seen.add(byte)
  return { bytes: raw.length, distinct: seen.size }
}

async function listWindows() {
  const payload = await call('list_windows', {}, { timeoutMs: 30000 })
  return payload.windows ?? []
}

/** Windows whose executable name matches, so a caller can refuse a dirty desktop. */
export async function windowsOf(appName) {
  return (await listWindows()).filter((entry) => entry.app_name === appName)
}

/**
 * The system's focused element, sampled through any window's pid.
 *
 * `debug_window_info` reports the globally focused element regardless of the pid
 * asked about (measurable: query one app and get another app's control). Sampling
 * before a launch is what makes "the foreground came back" a real assertion
 * instead of a comparison against a baseline that may already be the app.
 */
export async function sampleFocus() {
  const windows = await listWindows()
  const anyPid = windows.find((entry) => entry.pid)?.pid
  if (!anyPid) return null
  const payload = await call('debug_window_info', { pid: anyPid, session: SESSION }, { timeoutMs: 30000 })
  return payload.focused_element ?? null
}

/**
 * Launch the portable package and wait for a window that is actually rendered.
 *
 * The launch response reports the window before it has laid out: bounds are the
 * minimized sentinel and a capture fails. Waiting for `minimized: false` and a
 * real width is what makes the geometry check mean anything.
 */
export async function openDesktop({ appPath, timeoutMs = 90000 } = {}) {
  await ensureDaemon()
  await call('start_session', { session: SESSION }, { timeoutMs: 30000 })
  const launch = await call('launch_app', { path: toDriverPath(appPath), session: SESSION }, { timeoutMs: 120000 })
  const pid = launch.pid
  if (!pid) throw new CuaError('launch_app returned no pid', { detail: JSON.stringify(launch).slice(0, 400) })

  const deadline = Date.now() + timeoutMs
  let window = null
  while (Date.now() < deadline) {
    const windows = (await listWindows()).filter((entry) => entry.pid === pid)
    window = windows.find((entry) => entry.is_on_screen && !entry.minimized && (entry.bounds?.width ?? 0) > 200)
    if (window) break
    await new Promise((resolve) => setTimeout(resolve, 700))
  }
  if (!window) {
    throw new CheckFailure(`pid ${pid} produced no rendered window within ${timeoutMs}ms`)
  }

  const desktop = {
    pid,
    windowId: window.window_id,
    launchedActive: Boolean(launch.active),
    bounds: window.bounds,

    async state(extra = {}) {
      return call('get_window_state', { pid, window_id: window.window_id, session: SESSION, ...extra })
    },

    /** One read: the tree as markdown, plus the capture that came with it. */
    async read(extra = {}) {
      const payload = await desktop.state(extra)
      const state = payload.structuredContent?.state ?? payload
      return {
        payload,
        state,
        tree: payload.tree_markdown ?? state.tree_markdown ?? '',
        title: state.window_title ?? '',
        bounds: state.window_bounds ?? null,
        snapshotId: state.snapshot_id ?? null,
        revision: state.ui_tree_revision ?? null,
        screenshot: payload.screenshot_png_b64 ?? state.screenshot_png_b64 ?? null,
        complete: state.elements_complete ?? null,
        elementCount: state.element_count ?? null,
      }
    },

    /**
     * Run a batch. `foreground_fallback` lets the driver escalate the steps whose
     * input the window class refuses, and put the user's window back afterwards.
     */
    async steps(steps, { observe = true, deliveryMode = null, timeoutMs = 120000 } = {}) {
      const args = { pid, window_id: window.window_id, session: SESSION, steps, foreground_fallback: true }
      if (observe) args.observe = {}
      if (deliveryMode) args.delivery_mode = deliveryMode
      const payload = await call('run_steps', args, { timeoutMs })
      if (payload.ok === false) {
        const failed = payload.steps?.find((step) => step.ok === false)
        const where = failed ? `step ${failed.index} (${failed.code ?? 'failed'})` : (payload.code ?? 'failed')
        throw new CuaError(`run_steps failed at ${where}: ${failed?.message ?? payload.detail ?? 'no detail'}`, {
          code: payload.code ?? failed?.code ?? 'batch_failed',
          detail: JSON.stringify(payload).slice(0, 1200),
        })
      }
      const observed = payload.observation?.state ?? null
      return { payload, observed, diff: observed?.tree_diff ?? '', diffCounts: observed?.diff_counts ?? null }
    },

    /** System focus, read from the driver rather than guessed from z-order. */
    async focus() {
      const payload = await call('debug_window_info', { pid, session: SESSION }, { timeoutMs: 30000 })
      return payload.focused_element ?? null
    },

    /**
     * Close the way a person does, then escalate only if the window survives.
     *
     * The shell exposes its own close control, so clicking it exercises the app's
     * shutdown path instead of tearing the process out from under it. `kill_app`
     * is the fallback the driver documents for windows that ignore WM_CLOSE.
     */
    async close({ timeoutMs = 20000 } = {}) {
      const gone = async (waitMs) => {
        const deadline = Date.now() + waitMs
        while (Date.now() < deadline) {
          const windows = await listWindows()
          if (!windows.some((entry) => entry.pid === pid)) return true
          await new Promise((resolve) => setTimeout(resolve, 400))
        }
        return false
      }
      let polite = null
      try {
        await desktop.steps([{ click: { role: 'button', name: '关闭' } }], { observe: false, timeoutMs: 30000 })
        polite = 'close-control'
      } catch (error) {
        polite = `close-control failed: ${error.message}`
      }
      if (await gone(10000)) return { closed: true, via: polite }
      let kill = null
      try {
        await call('kill_app', { pid, session: SESSION }, { timeoutMs: 30000 })
        kill = 'kill_app'
      } catch (error) {
        kill = `kill_app failed: ${error.message}`
      }
      const closed = await gone(timeoutMs)
      return { closed, via: closed ? kill : 'none', polite, kill }
    },
  }
  return desktop
}
