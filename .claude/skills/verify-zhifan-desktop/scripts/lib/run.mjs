/**
 * Run lifecycle for desktop verification: isolated directories, the app
 * environment, the WebDriver process and its single-instance lock.
 *
 * Everything this module starts, it records by PID. Nothing is ever stopped by
 * process name: the machine has other 知返 instances (dev servers, another
 * agent's run) and killing those would corrupt someone else's session.
 */

import { execFile } from 'node:child_process'
import { createServer } from 'node:net'
import { existsSync } from 'node:fs'
import { mkdir, readFile, readdir, rm, stat, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { promisify } from 'node:util'

const execFileAsync = promisify(execFile)

export const SKILL_DIR = path.resolve(fileURLToPath(new URL('../../', import.meta.url)))
export const REPO_ROOT = process.env.ZHIFAN_REPO_ROOT
  ? path.resolve(process.env.ZHIFAN_REPO_ROOT)
  : path.resolve(SKILL_DIR, '../../..')

export const LOGS_DIR = path.join(REPO_ROOT, '.logs/verify-desktop')
const LOCK_FILE = path.join(LOGS_DIR, 'active-run.json')
const DRIVER_CACHE = path.join(LOGS_DIR, 'toolchain')

export const APP_BINARY = path.join(REPO_ROOT, 'frontend/src-tauri/target/release/zhifan-desktop')
export const BACKEND_PYTHON = path.join(REPO_ROOT, 'backend/.venv/bin/python')

/** Smallest useful sample: one readable Markdown document with two sections. */
export const SAMPLE_MARKDOWN = `# 间隔复习的最小可行做法

间隔复习不是把卡片堆得越多越好，而是让每一次回忆都发生在「快要忘记」的位置。

## 一、先定判据

一个知识点要能被判对错，才值得做成卡片。判据写不清楚的内容，先放回资料里读完再拆。

## 二、再定节奏

第一次复习放在当天结束前，第二次放在第二天，之后按 3、7、14 天拉开。每次只回忆，不重读。
`

export function sha256(text) {
  return execFileAsync('sha256sum', [], { input: text }).catch(() => null)
}

export function stamp() {
  return new Date().toISOString().replace(/[-:]/g, '').replace(/\..+$/, '').replace('T', '-')
}

export async function freePort() {
  const server = createServer()
  await new Promise((resolve, reject) => {
    server.once('error', reject)
    server.listen(0, '127.0.0.1', resolve)
  })
  const { port } = server.address()
  await new Promise((resolve) => server.close(resolve))
  return port
}

/** Synchronous on purpose: every call site is a boolean condition, not a promise. */
export function pidAlive(pid) {
  if (!pid) return false
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

async function readJson(file) {
  try {
    return JSON.parse(await readFile(file, 'utf8'))
  } catch {
    return null
  }
}

/**
 * Refuse to start a second desktop under automation. libwebkit2gtk allows one
 * automation context per session bus, and two runs sharing one data root would
 * make every assertion ambiguous.
 */
export async function acquireLock({ label }) {
  const existing = await readJson(LOCK_FILE)
  if (existing && pidAlive(existing.driverPid)) {
    throw new Error(
      `another desktop verification run is live: ${existing.runDir} (driver pid ${existing.driverPid}). ` +
        `Run "stop" on it, or drive that instance instead of starting a second one.`,
    )
  }
  if (existing) await rm(LOCK_FILE, { force: true })
  return async (record) => {
    await mkdir(LOGS_DIR, { recursive: true })
    await writeFile(LOCK_FILE, `${JSON.stringify({ label, ...record }, null, 2)}\n`)
  }
}

export async function releaseLock() {
  const existing = await readJson(LOCK_FILE)
  if (existing && !pidAlive(existing.driverPid)) await rm(LOCK_FILE, { force: true })
}

export async function readLock() {
  return readJson(LOCK_FILE)
}

/** Newest mtime under `dir`, ignoring heavy build output. */
async function newestMtime(dir, { skip = new Set(['node_modules', 'target', 'dist', '.git']) } = {}) {
  let newest = 0
  let entries
  try {
    entries = await readdir(dir, { withFileTypes: true })
  } catch {
    return 0
  }
  for (const entry of entries) {
    if (skip.has(entry.name)) continue
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) {
      newest = Math.max(newest, await newestMtime(full, { skip }))
    } else if (entry.isFile()) {
      const info = await stat(full)
      newest = Math.max(newest, info.mtimeMs)
    }
  }
  return newest
}

export async function appBinaryInfo() {
  const exists = existsSync(APP_BINARY)
  if (!exists) return { exists: false, path: APP_BINARY }
  const info = await stat(APP_BINARY)
  const sourceMtime = Math.max(
    await newestMtime(path.join(REPO_ROOT, 'frontend/src-tauri/src')),
    await newestMtime(path.join(REPO_ROOT, 'frontend/src')),
  )
  return {
    exists: true,
    path: APP_BINARY,
    mtime: info.mtime.toISOString(),
    stale: info.mtimeMs < sourceMtime,
    sourceMtime: new Date(sourceMtime).toISOString(),
  }
}

/**
 * The unbundled release build: the same binary the installer wraps, produced by
 * the same Tier 2 command, without MSI/deb/AppImage packaging. That is the
 * cheapest artifact that still exercises the Rust shell, the IPC worker and the
 * embedded frontend assets.
 */
export async function buildUnbundled({ logPath }) {
  const frontendDir = path.join(REPO_ROOT, 'frontend')
  const started = Date.now()
  const command = 'npm run tauri build -- --no-bundle'
  const result = await new Promise((resolve) => {
    const child = execFile(
      'npm',
      ['run', 'tauri', 'build', '--', '--no-bundle'],
      { cwd: frontendDir, maxBuffer: 64 * 1024 * 1024 },
      (error, stdout, stderr) => resolve({ error, stdout, stderr }),
    )
    child.on('error', (error) => resolve({ error, stdout: '', stderr: String(error) }))
  })
  const output = `${result.stdout ?? ''}${result.stderr ?? ''}`
  await mkdir(path.dirname(logPath), { recursive: true })
  await writeFile(logPath, `${command}\n\n${output}`)
  return {
    command,
    exitCode: result.error ? (result.error.code ?? 1) : 0,
    elapsedMs: Date.now() - started,
    log: logPath,
    ok: !result.error && existsSync(APP_BINARY),
    tail: output.trim().split('\n').slice(-8),
  }
}

/** WebKitWebDriver next to the app we are driving, never a system-wide one we did not check. */
export async function resolveWebKitDriver() {
  const candidates = [
    process.env.WEBKIT_WEBDRIVER,
    path.join(DRIVER_CACHE, 'usr/bin/WebKitWebDriver'),
    '/usr/bin/WebKitWebDriver',
    '/usr/local/bin/WebKitWebDriver',
  ].filter(Boolean)
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate
  }
  return null
}

export async function webkitVersion() {
  const candidates = [
    '/usr/lib/x86_64-linux-gnu/libwebkit2gtk-4.1.so.0',
    '/usr/lib/aarch64-linux-gnu/libwebkit2gtk-4.1.so.0',
  ]
  for (const candidate of candidates) {
    const resolved = await readlinkSafe(candidate)
    if (resolved) return path.basename(resolved)
  }
  return null
}

async function readlinkSafe(file) {
  try {
    const { stdout } = await execFileAsync('readlink', ['-f', file])
    return stdout.trim()
  } catch {
    return null
  }
}

/** Port owner as the kernel reports it; `null` means nobody (or not visible). */
export async function portOwner(port) {
  try {
    const { stdout } = await execFileAsync('ss', ['-ltnp', `sport = :${port}`])
    const match = stdout.match(/pid=(\d+)/)
    return match ? Number(match[1]) : null
  } catch {
    return null
  }
}

export function appEnv({ runDir }) {
  const home = path.join(runDir, 'home')
  return {
    HOME: home,
    XDG_DATA_HOME: path.join(home, '.local/share'),
    XDG_CONFIG_HOME: path.join(home, '.config'),
    XDG_CACHE_HOME: path.join(home, '.cache'),
    XDG_STATE_HOME: path.join(home, '.local/state'),
    ...(process.env.XDG_RUNTIME_DIR ? { XDG_RUNTIME_DIR: process.env.XDG_RUNTIME_DIR } : {}),
    ...(process.env.DISPLAY ? { DISPLAY: process.env.DISPLAY } : {}),
    ...(process.env.WAYLAND_DISPLAY ? { WAYLAND_DISPLAY: process.env.WAYLAND_DISPLAY } : {}),
    // The interpreter itself may live outside the default loader path: on the CI
    // runners `actions/setup-python` installs 3.12 under its tool cache, so
    // `backend/.venv/bin/python` only starts when LD_LIBRARY_PATH points at that
    // cache. Without it the IPC worker dies immediately with
    // "libpython3.12.so.1.0: cannot open shared object file", and the app reports
    // "backend worker is not running" with no further detail.
    ...(process.env.LD_LIBRARY_PATH ? { LD_LIBRARY_PATH: process.env.LD_LIBRARY_PATH } : {}),
    ZHIFAN_REPO_ROOT: REPO_ROOT,
    ZHIFAN_PYTHON_PATH: BACKEND_PYTHON,
    ZHIFAN_IPC_DATA_DIR: path.join(runDir, 'data'),
    TAURI_WEBVIEW_AUTOMATION: 'true',
    // Software rendering: a headless/WSLg session has no usable GPU node, and a
    // failed DMABUF renderer aborts the WebView before the first paint.
    LIBGL_ALWAYS_SOFTWARE: '1',
    WEBKIT_DISABLE_DMABUF_RENDERER: '1',
    WEBKIT_DISABLE_COMPOSITING_MODE: '1',
  }
}

export async function makeRunDir({ label }) {
  const dir = path.join(LOGS_DIR, `${stamp()}-${label}`)
  for (const sub of ['home', 'data', 'evidence']) {
    await mkdir(path.join(dir, sub), { recursive: true })
  }
  await writeFile(path.join(dir, 'data/.keep'), '')
  await writeFile(
    path.join(dir, 'sample.md'),
    SAMPLE_MARKDOWN,
  )
  return dir
}

export async function stateFile(runDir) {
  return path.join(runDir, 'state.json')
}

export async function readState(runDir) {
  return readJson(await stateFile(runDir))
}

export async function writeState(runDir, state) {
  await writeFile(await stateFile(runDir), `${JSON.stringify(state, null, 2)}\n`)
}

export async function gitFacts() {
  const facts = {}
  for (const [key, args] of Object.entries({
    head: ['rev-parse', 'HEAD'],
    branch: ['rev-parse', '--abbrev-ref', 'HEAD'],
    status: ['status', '--short'],
  })) {
    try {
      const { stdout } = await execFileAsync('git', args, { cwd: REPO_ROOT })
      facts[key] = stdout.trim()
    } catch (error) {
      facts[key] = `unavailable: ${error.message}`
    }
  }
  facts.dirty = Boolean(facts.status)
  return facts
}

/**
 * Read-only SQLite facts. Opens the run's database with `mode=ro`, so a driver
 * can never turn "the row exists" into "the driver put it there".
 */
export async function sqliteQuery(runDir, sql, params = []) {
  const dbPath = path.join(runDir, 'data/index/zhifan.sqlite3')
  if (!existsSync(dbPath)) throw new Error(`no database yet at ${dbPath}`)
  const script = `
import json, sqlite3, sys
sql = sys.argv[1]
params = json.loads(sys.argv[2])
conn = sqlite3.connect(f"file:${dbPath}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
print(json.dumps(rows, ensure_ascii=False))
`
  const { stdout } = await execFileAsync('python3', ['-c', script, sql, JSON.stringify(params)])
  return JSON.parse(stdout)
}

/** Table counts the feature map refers to; a missing table is reported, not hidden. */
export async function tableCounts(runDir) {
  const tables = [
    'documents',
    'learning_units',
    'study_threads',
    'notes',
    'note_revisions',
    'review_tasks',
    'answer_attempts',
    'objective_versions',
    // Model calls are a countable fact: a deterministic run must leave this at 0.
    'provider_calls',
  ]
  const counts = {}
  for (const table of tables) {
    try {
      const rows = await sqliteQuery(runDir, `SELECT COUNT(*) AS n FROM ${table}`)
      counts[table] = rows[0].n
    } catch (error) {
      counts[table] = `unavailable: ${String(error.message).split('\n')[0]}`
    }
  }
  return counts
}

/** Stop a driver (and everything the app spawned) by the PID we recorded. */
export async function stopRecorded(state) {
  const pids = [state?.driverPid].filter(Boolean)
  const notes = []
  for (const pid of pids) {
    if (!pidAlive(pid)) {
      notes.push(`driver pid ${pid} already gone`)
      continue
    }
    try {
      process.kill(-pid, 'SIGTERM')
      notes.push(`SIGTERM -> process group ${pid}`)
    } catch {
      try {
        process.kill(pid, 'SIGTERM')
        notes.push(`SIGTERM -> pid ${pid}`)
      } catch (error) {
        notes.push(`SIGTERM failed for ${pid}: ${error.message}`)
      }
    }
  }
  const deadline = Date.now() + 8000
  while (Date.now() < deadline && pids.some(pidAlive)) {
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  for (const pid of pids.filter(pidAlive)) {
    try {
      process.kill(-pid, 'SIGKILL')
      notes.push(`SIGKILL -> process group ${pid}`)
    } catch {
      try {
        process.kill(pid, 'SIGKILL')
        notes.push(`SIGKILL -> pid ${pid}`)
      } catch (error) {
        notes.push(error.code === 'ESRCH' ? `pid ${pid} gone before SIGKILL` : `SIGKILL failed for ${pid}: ${error.message}`)
      }
    }
  }
  return notes
}

/**
 * Create one WebDriver session: this is the moment the app binary starts.
 *
 * Ready means the WebView loaded the shipped assets over `tauri://` and the
 * Python IPC worker answered a real API call. A process that exists but has no
 * backend is not ready, and saying otherwise would let a dead backend look like
 * a UI bug later.
 */
export async function createAppSession({ port, runDir, timeoutMs = 60000 }) {
  const { WebDriverSession, apiGet } = await import('./w3c.mjs')
  const session = await WebDriverSession.create({ port, binary: APP_BINARY, args: [] })
  const deadline = Date.now() + timeoutMs
  let lastError = null
  let url = null
  let version = null
  while (Date.now() < deadline) {
    try {
      url = await session.getUrl()
      if (url.startsWith('tauri://')) {
        // The shell renders its own startup gate until the local space is ready;
        // `ready` means that gate is gone, not that the process answered once.
        const gateOpen = await session.executeSync(
          'return Boolean(document.querySelector(\'[data-testid="desktop-startup-gate"]\'));',
          [],
        )
        const health = await apiGet(session, '/api/version')
        if (!gateOpen && health.status === 200) {
          return { session, url, version: health.json }
        }
        version = health.json
      }
    } catch (error) {
      lastError = error
    }
    await new Promise((resolve) => setTimeout(resolve, 300))
  }
  throw new Error(
    `desktop app never became ready within ${timeoutMs}ms: url=${url ?? 'unknown'} ` +
      `backend=${version ? 'answered once' : 'never answered'} gate=${lastError?.message ?? 'still open'} (run dir ${runDir})`,
  )
}

/**
 * Fingerprint of the repository's real `data/` tree.
 *
 * The run must leave it byte-identical: the isolated data root is what makes a
 * desktop run safe to repeat on a developer machine.
 */
export async function repoDataFingerprint() {
  const dataDir = path.join(REPO_ROOT, 'data')
  const entries = []
  async function walk(dir) {
    let children
    try {
      children = await readdir(dir, { withFileTypes: true })
    } catch {
      return
    }
    for (const child of children) {
      if (child.name === '.gitkeep') continue
      const full = path.join(dir, child.name)
      if (child.isDirectory()) {
        await walk(full)
      } else if (child.isFile()) {
        const info = await stat(full)
        entries.push(`${path.relative(REPO_ROOT, full)} ${info.size} ${Math.round(info.mtimeMs)}`)
      }
    }
  }
  await walk(dataDir)
  entries.sort()
  const { createHash } = await import('node:crypto')
  const digest = createHash('sha256').update(entries.join('\n')).digest('hex')
  return { files: entries.length, digest, entries }
}

/** Copy the app's own diagnostic log (fixed event codes only) into evidence. */
export async function copyDiagnostics(runDir, evidenceDir, name = 'app-diagnostics.log') {
  const source = path.join(runDir, 'home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log')
  if (!existsSync(source)) return null
  const content = await readFile(source, 'utf8')
  await writeFile(path.join(evidenceDir, name), content)
  return name
}
