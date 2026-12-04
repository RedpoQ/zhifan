#!/usr/bin/env node
/**
 * 知返 desktop verification harness.
 *
 *   node .claude/skills/verify-desktop/scripts/harness.mjs build
 *   node .claude/skills/verify-desktop/scripts/harness.mjs launch --label material
 *   node .claude/skills/verify-desktop/scripts/harness.mjs doctor <run-dir>
 *   node .claude/skills/verify-desktop/scripts/harness.mjs drive <scenario> --run <run-dir>
 *   node .claude/skills/verify-desktop/scripts/harness.mjs windows [scenario] --package <dir> [--with-input]
 *   node .claude/skills/verify-desktop/scripts/harness.mjs stop <run-dir>
 *   node .claude/skills/verify-desktop/scripts/harness.mjs run <scenario> [--label x] [--record]
 *   node .claude/skills/verify-desktop/scripts/harness.mjs list
 *
 * The app under test is the real Tauri desktop shell: WebKitWebDriver starts the
 * unbundled release binary, the Rust shell starts the Python IPC worker, and the
 * worker reads the run's isolated data root. No HTTP server, no browser profile,
 * no fixtures inside `data/`.
 */

import { closeSync, existsSync, openSync } from 'node:fs'
import { spawn } from 'node:child_process'
import path from 'node:path'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

import {
  APP_BINARY,
  BACKEND_PYTHON,
  REPO_ROOT,
  appBinaryInfo,
  appEnv,
  acquireLock,
  buildUnbundled,
  createAppSession,
  freePort,
  gitFacts,
  makeRunDir,
  pidAlive,
  portOwner,
  readLock,
  readState,
  releaseLock,
  resolveWebKitDriver,
  stopRecorded,
  tableCounts,
  webkitVersion,
  writeState,
} from './lib/run.mjs'
import { Evidence } from './lib/evidence.mjs'
import { WebDriverSession, apiGet } from './lib/w3c.mjs'

const SCENARIOS_DIR = path.join(path.dirname(fileURLToPath(import.meta.url)), 'drive')

function parseArgs(argv) {
  const [command, ...rest] = argv
  const positionals = []
  const flags = {}
  for (let index = 0; index < rest.length; index += 1) {
    const token = rest[index]
    if (token.startsWith('--')) {
      const key = token.slice(2)
      const next = rest[index + 1]
      if (next && !next.startsWith('--')) {
        flags[key] = next
        index += 1
      } else {
        flags[key] = true
      }
    } else {
      positionals.push(token)
    }
  }
  return { command, positionals, flags }
}

function blocked(message, details = {}) {
  const payload = { status: 'BLOCKED', message, ...details }
  console.log(JSON.stringify(payload, null, 2))
  process.exitCode = 3
}

/** Only variables the app legitimately needs; provider keys never inherit. */
const ENV_ALLOWLIST = [
  'PATH',
  'LANG',
  'LC_ALL',
  'TZ',
  'DISPLAY',
  'WAYLAND_DISPLAY',
  'XDG_RUNTIME_DIR',
  'DBUS_SESSION_BUS_ADDRESS',
]

function driverEnv(runDir) {
  const env = {}
  for (const name of ENV_ALLOWLIST) {
    if (process.env[name]) env[name] = process.env[name]
  }
  return { ...env, ...appEnv({ runDir }) }
}

async function requireDriver() {
  const driver = await resolveWebKitDriver()
  if (!driver) {
    blocked(
      'WebKitWebDriver not found. Install it without root (no package manager needed): ' +
        'bash .claude/skills/verify-desktop/scripts/install-webkit-driver.sh',
      { searched: ['WEBKIT_WEBDRIVER', '.logs/verify-desktop/toolchain/usr/bin/WebKitWebDriver', '/usr/bin/WebKitWebDriver'] },
    )
    return null
  }
  return driver
}

async function startDriver({ runDir }) {
  const { credentials, ...state } = {}
  const driver = await requireDriver()
  if (!driver) return null
  const port = await freePort()
  const logPath = path.join(runDir, 'driver.log')
  const out = writeFileHandle(logPath)
  const child = spawn(driver, [`--port=${port}`], {
    env: driverEnv(runDir),
    cwd: REPO_ROOT,
    detached: true,
    stdio: ['ignore', out, out],
  })
  child.unref()
  closeSync(out)
  await waitForPort(port, 8000)
  return { driver, port, pid: child.pid, logPath, ...state }
}

/** An fd, not a FileHandle: the child owns the write end and the parent never holds one. */
function writeFileHandle(file) {
  return openSync(file, 'a')
}

async function waitForPort(port, timeoutMs) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const response = await fetch(`http://127.0.0.1:${port}/status`, { method: 'GET' })
      if (response.status < 500) return
    } catch {
      // not listening yet
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw new Error(`WebKitWebDriver did not listen on port ${port} within ${timeoutMs}ms`)
}

async function attachState(runDir) {
  const state = await readState(runDir)
  if (!state) throw new Error(`no state.json in ${runDir}`)
  if (!pidAlive(state.driverPid)) throw new Error(`driver pid ${state.driverPid} is not running`)
  return { state, session: new WebDriverSession({ port: state.port, sessionId: state.sessionId }) }
}

async function commandLaunch(flags) {
  const label = typeof flags.label === 'string' ? flags.label : 'desktop'
  if (!existsSync(APP_BINARY)) {
    blocked(`unbundled app binary missing: ${APP_BINARY}. Run "build" first.`)
    return
  }
  if (!existsSync(BACKEND_PYTHON)) {
    blocked(`backend interpreter missing: ${BACKEND_PYTHON}. See docs/TEST_GATE.md; this harness does not install dependencies.`)
    return
  }
  const setLock = await acquireLock({ label })
  const runDir = await makeRunDir({ label })
  const facts = await gitFacts()
  const binary = await appBinaryInfo()
  const driver = await startDriver({ runDir })
  if (!driver) return
  await setLock({ runDir, driverPid: driver.pid })
  let created
  try {
    created = await createAppSession({ port: driver.port, runDir })
  } catch (error) {
    await stopRecorded({ driverPid: driver.pid })
    await writeFile(path.join(runDir, 'launch-failure.txt'), `${error.stack ?? error.message}\n`)
    blocked(`session creation failed: ${error.message}`, { runDir, driverLog: driver.logPath })
    return
  }
  const state = {
    runId: path.basename(runDir),
    runDir,
    label,
    candidate: facts,
    binary,
    driverPid: driver.pid,
    driverPath: driver.driver,
    port: driver.port,
    sessionId: created.session.sessionId,
    appUrl: created.url,
    backendVersion: created.version,
    webkit: await webkitVersion(),
    startedAt: new Date().toISOString(),
  }
  await writeState(runDir, state)
  await writeFile(
    path.join(runDir, 'run.txt'),
    [
      `run-id: ${state.runId}`,
      `candidate: ${facts.head}${facts.dirty ? ' (dirty worktree)' : ''}`,
      `binary: ${binary.path}`,
      `binary-mtime: ${binary.mtime}`,
      `driver: ${driver.driver} (pid ${driver.pid}, port ${driver.port})`,
      `webkit: ${state.webkit}`,
      `app-url: ${state.appUrl}`,
      `data-root: ${path.join(runDir, 'data')}`,
      `home: ${path.join(runDir, 'home')}`,
    ].join('\n') + '\n',
  )
  console.log(JSON.stringify({ status: 'READY', ...state }, null, 2))
}

async function commandDoctor(runDirArg) {
  const runDir = runDirArg ?? (await readLock())?.runDir
  if (!runDir) {
    blocked('no run directory given and no active run recorded')
    return
  }
  const checks = []
  const add = (name, status, detail) => checks.push({ name, status, detail })

  const state = await readState(runDir)
  add('state-file', state ? 'PASS' : 'FAIL', state ? path.join(runDir, 'state.json') : 'missing')

  if (state) {
    const alive = pidAlive(state.driverPid)
    add('driver-pid', alive ? 'PASS' : 'FAIL', `pid ${state.driverPid} alive=${alive}`)
    const owner = await portOwner(state.port)
    add(
      'port-owner',
      owner === state.driverPid ? 'PASS' : 'FAIL',
      `port ${state.port} owned by ${owner ?? 'nobody'}, expected ${state.driverPid}`,
    )

    let session = null
    try {
      session = new WebDriverSession({ port: state.port, sessionId: state.sessionId })
      const url = await session.getUrl()
      add('session', url.startsWith('tauri://') ? 'PASS' : 'FAIL', `url=${url}`)
      const version = await apiGet(session, '/api/version')
      add('ipc-backend', version.status === 200 ? 'PASS' : 'FAIL', `GET /api/version -> ${version.status}`)
    } catch (error) {
      add('session', 'FAIL', error.message)
    }

    const diagnostics = path.join(runDir, 'home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log')
    if (existsSync(diagnostics)) {
      const lines = (await readFile(diagnostics, 'utf8')).trim().split('\n')
      const lastStart = lines.findLastIndex((line) => line.includes('process.start'))
      const after = lastStart >= 0 ? lines.slice(lastStart) : lines
      const ready = after.filter((line) => line.includes('backend.autostart.finished ok=true'))
      add('backend-autostart', ready.length ? 'PASS' : 'FAIL', ready.at(-1) ?? 'no ok=true autostart after last process.start')
    } else {
      add('backend-autostart', 'FAIL', `missing ${diagnostics}`)
    }

    const db = path.join(runDir, 'data/index/zhifan.sqlite3')
    add('isolated-data-root', existsSync(db) ? 'PASS' : 'FAIL', db)

    const binary = await appBinaryInfo()
    add('binary-fresh', binary.exists && !binary.stale ? 'PASS' : 'WARN', `built ${binary.mtime ?? 'never'}`)

    if (session) {
      try {
        const counts = await tableCounts(runDir)
        add('database-readable', 'PASS', JSON.stringify(counts))
      } catch (error) {
        add('database-readable', 'FAIL', error.message)
      }
    }
  }

  const status = checks.some((check) => check.status === 'FAIL') ? 'FAIL' : 'READY'
  console.log(JSON.stringify({ status, runDir, checks }, null, 2))
  if (status === 'FAIL') process.exitCode = 1
}

async function loadScenario(id) {
  const file = path.join(SCENARIOS_DIR, `${id}.mjs`)
  if (!existsSync(file)) throw new Error(`unknown scenario "${id}"; expected ${file}`)
  return import(file)
}

async function runScenario({ id, runDir, state, session, record }) {
  const scenario = await loadScenario(id)
  const evidence = new Evidence({ runDir, scenario: id })
  await evidence.init()
  const context = {
    runDir,
    state,
    session,
    evidence,
    repoRoot: REPO_ROOT,
    samplePath: path.join(runDir, 'sample.md'),
    notes: [],
    record,
  }
  if (record) await evidence.startRecording(session)
  let result
  try {
    result = await scenario.default(context)
    result = { status: 'PASS', ...result }
  } catch (error) {
    // A red nightly that cannot say why forces a re-run to find out. The reason
    // goes into `notes` (which the workflow prints) and into a `::error::`
    // annotation (which the check list shows inline), not only into result.json.
    result = {
      status: 'FAIL',
      failure: `${error.message}`,
      stack: error.stack,
      notes: [`failure: ${error.message}`],
    }
    try {
      // A scenario that restarted the app replaced its own session; photograph
      // whatever session is current so the failure state is still readable.
      await evidence.proof(context.session ?? session, 'failure-state')
    } catch {
      // a dead session cannot be photographed
    }
  } finally {
    if (record) {
      const recording = await evidence.stopRecording()
      const retention = await evidence.applyRetention(result.status)
      context.notes.push(
        `recording: ${recording.frames} frames, video=${recording.video}`
        + ` (${recording.videoNote}); retention: kept ${retention.kept}, removed ${retention.removed} (${retention.policy})`,
      )
    }
    await evidence.finish({
      ...result,
      // Every conclusion names the candidate it ran on: a PASS without a SHA is not evidence.
      candidate: state.candidate?.head ?? 'unknown',
      candidateDirty: state.candidate?.dirty ?? null,
      binary: state.binary?.path ?? null,
      appUrl: state.appUrl,
      notes: [...(result.notes ?? []), ...context.notes],
    })
  }
  console.log(
    JSON.stringify(
      {
        status: result.status,
        runDir,
        evidence: evidence.dir,
        failure: result.failure ?? null,
        notes: result.notes ?? [],
      },
      null,
      2,
    ),
  )
  if (result.status !== 'PASS') {
    console.log(`::error::desktop journey ${scenario.name ?? ''} ${result.status}: ${result.failure ?? 'no failure message'}`.trim())
    process.exitCode = 1
  }
  return result
}

async function commandDrive(positionals, flags) {
  const id = positionals[0]
  if (!id) {
    blocked('scenario id required; run "list" to see the scenarios')
    return
  }
  const runDir = typeof flags.run === 'string' ? flags.run : (await readLock())?.runDir
  if (!runDir) {
    blocked('no --run <run-dir> given and no active run recorded')
    return
  }
  const { state, session } = await attachState(runDir)
  const scenario = await loadScenario(id)
  if (scenario.meta?.drivers && !scenario.meta.drivers.includes('webkit')) {
    blocked(
      `scenario "${id}" runs on: ${scenario.meta.drivers.join(', ')}. `
        + 'Use the "windows" command for the cua lane.',
    )
    return
  }
  await runScenario({ id, runDir, state, session, record: Boolean(flags.record) })
}

/**
 * The Windows lane. It launches the portable package through cua-driver and
 * builds its own context, because there is no WebKitWebDriver session to attach
 * and no isolated data root to hand over (`launch_app` takes no environment).
 */
async function commandWindows(positionals, flags) {
  const id = positionals[0] ?? 'windows-surface'
  const packagePath = typeof flags.package === 'string' ? flags.package : null
  if (!packagePath) {
    blocked('--package <portable package dir> is required: the windows lane drives a shipped artifact')
    return
  }
  if (!process.env.ZHIFAN_CUA_DRIVER) {
    blocked('ZHIFAN_CUA_DRIVER is not set, so this machine has no cua-driver binary to drive the window')
    return
  }
  const scenario = await loadScenario(id)
  if (scenario.meta?.drivers && !scenario.meta.drivers.includes('cua')) {
    blocked(`scenario "${id}" does not run on the cua lane (drivers: ${scenario.meta.drivers.join(', ')})`)
    return
  }
  const runDir = typeof flags.run === 'string' ? flags.run : await makeRunDir({ label: 'windows' })
  const evidence = new Evidence({ runDir, scenario: id })
  await evidence.init()
  const notes = []
  // `--with-input` asks for the checks that must borrow the foreground.
  // `parseArgs` stores a following non-`--` token as this flag's value, so pass it
  // last (or immediately before another `--flag`); either way presence wins here.
  const withInput = Boolean(flags['with-input'])
  const facts = await gitFacts()
  let result
  try {
    result = await scenario.default({ runDir, evidence, notes, repoRoot: REPO_ROOT, packagePath, withInput })
    result = { status: 'PASS', ...result }
  } catch (error) {
    result = { status: error.name === 'CheckFailure' && /^BLOCKED:/.test(error.message) ? 'BLOCKED' : 'FAIL', failure: error.message, stack: error.stack }
  } finally {
    await evidence.finish({
      ...result,
      candidate: facts?.head ?? 'unknown',
      candidateDirty: facts?.dirty ?? null,
      binary: packagePath,
      appUrl: 'http://tauri.localhost/',
      lane: 'cua',
      notes: [...(result.notes ?? []), ...notes],
    })
  }
  console.log(JSON.stringify({ status: result.status, runDir, evidence: evidence.dir, failure: result.failure ?? null }, null, 2))
  if (result.status !== 'PASS') process.exitCode = result.status === 'BLOCKED' ? 3 : 1
  return result
}

async function commandStop(runDirArg) {
  const runDir = runDirArg ?? (await readLock())?.runDir
  if (!runDir) {
    blocked('no run directory given and no active run recorded')
    return
  }
  const state = await readState(runDir)
  if (!state) {
    blocked(`no state.json in ${runDir}`)
    return
  }
  try {
    const session = new WebDriverSession({ port: state.port, sessionId: state.sessionId })
    await session.delete()
  } catch {
    // A session that is already gone is not a cleanup failure.
  }
  const notes = await stopRecorded(state)
  await releaseLock()
  const owner = await portOwner(state.port)
  console.log(
    JSON.stringify(
      { status: owner ? 'PARTIAL' : 'STOPPED', runDir, actions: notes, port: state.port, portOwnerAfter: owner },
      null,
      2,
    ),
  )
  if (owner) process.exitCode = 1
}

async function commandRun(positionals, flags) {
  const id = positionals[0]
  if (!id) {
    blocked('scenario id required')
    return
  }
  const label = typeof flags.label === 'string' ? flags.label : id
  if (!flags['no-build']) {
    const binary = await appBinaryInfo()
    if (!binary.exists || binary.stale || flags.build) {
      console.error(`building unbundled desktop app (${APP_BINARY})`)
      const build = await buildUnbundled({ logPath: path.join(REPO_ROOT, '.logs/verify-desktop/build.log') })
      if (!build.ok) {
        blocked('tauri bundle build failed', { log: build.log, tail: build.tail })
        return
      }
      console.error(`build ok in ${Math.round(build.elapsedMs / 1000)}s`)
    }
  }
  // Reuse the launch path by invoking it in-process, then drive the same run dir.
  const before = await readLock()
  await commandLaunch({ label })
  if (process.exitCode) return
  const after = await readLock()
  const runDir = after?.runDir ?? before?.runDir
  try {
    const { state, session } = await attachState(runDir)
    await runScenario({ id, runDir, state, session, record: Boolean(flags.record) })
  } finally {
    if (!flags.keep) await commandStop(runDir)
  }
}

async function commandList() {
  const scenarios = []
  const { readdir } = await import('node:fs/promises')
  for (const entry of await readdir(SCENARIOS_DIR)) {
    if (!entry.endsWith('.mjs')) continue
    const module = await import(path.join(SCENARIOS_DIR, entry))
    scenarios.push({ id: entry.replace(/\.mjs$/, ''), ...module.meta })
  }
  console.log(JSON.stringify({ repoRoot: REPO_ROOT, scenarios }, null, 2))
}

async function main() {
  const { command, positionals, flags } = parseArgs(process.argv.slice(2))
  switch (command) {
    case 'build': {
      const build = await buildUnbundled({ logPath: path.join(REPO_ROOT, '.logs/verify-desktop/build.log') })
      console.log(JSON.stringify(build, null, 2))
      if (!build.ok) process.exitCode = 1
      break
    }
    case 'launch':
      await commandLaunch(flags)
      break
    case 'doctor':
      await commandDoctor(positionals[0])
      break
    case 'drive':
      await commandDrive(positionals, flags)
      break
    case 'windows':
      await commandWindows(positionals, flags)
      break
    case 'stop':
      await commandStop(positionals[0])
      break
    case 'run':
      await commandRun(positionals, flags)
      break
    case 'list':
      await commandList()
      break
    default:
      console.log('usage: harness.mjs <build|launch|doctor|drive|windows|run|stop|list> [...]')
      process.exitCode = 2
  }
}

main().catch((error) => {
  console.error(error.stack ?? String(error))
  process.exitCode = 1
})
