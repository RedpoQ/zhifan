// UI control sweep: click every control on every route, once, and record what happened.
//
// The existing checks are journey driven: each walks one happy path and touches
// about ten controls. Two shipped defects came from controls no journey visits
// (a model list that saved an id the backend does not know, credentials that go
// silent after a base-URL change). This script is the complementary pass: for
// every registered route it enumerates the interactive elements, clicks each one,
// and keeps the evidence in four buckets a reader can act on. Clicks happen in
// place; the page is reloaded from first-run defaults only when the previous click
// changed it (navigated, opened a panel, closed a region, wrote through a delete).
//
// Isolation: this run starts its own backend on an ephemeral port with a temporary
// data root and HOME, plus Vite on a CORS-allowed origin (4173, else 5174),
// and drives a one-off Chromium profile. It never reads the real `data/`, never
// calls a model, and never kills another run's processes.
//
// It does not fix anything it finds. Findings go to the report; a fix is a
// separate task with its own reproduction.
//
//   node frontend/scripts/sweep-controls.mjs
//   node frontend/scripts/sweep-controls.mjs --route /settings
//   node frontend/scripts/sweep-controls.mjs --fail-on-new
//
// Exit codes: 0 report written, 1 the run failed or --fail-on-new found new
// failures, 2 usage error (including an unknown --route, so a typo cannot turn
// into a silently empty sweep).
import { execFileSync } from 'node:child_process'
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, readdir, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { classifyOutcome } from './ui-sweep/classify.mjs'
import { controlId, guardReason } from './ui-sweep/identity.mjs'
import { diffRuns, renderMarkdown, summarize } from './ui-sweep/report.mjs'
import { genericIdSegments, registeredRoutePaths, routeKey, stripQuery } from './ui-sweep/routes.mjs'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repo = resolve(frontend, '..')

// --- options ---------------------------------------------------------------
const USAGE = `usage: node frontend/scripts/sweep-controls.mjs [options]
  --route <key>                  sweep only this route key (repeatable)
  --max-controls-per-route <n>   cap clicks per route (default 40)
  --settle-ms <n>                how long a click may take to settle (default 1200)
  --run-timeout-seconds <n>      whole-run timeout (default 2400)
  --route-timeout-seconds <n>    per-route hard timeout (default 90)
  --fail-on-new                  exit non-zero when the diff reports new failures
  --keep-scratch                 keep the temporary data root on success
  --help`
const FETCH_TIMEOUT_MS = 15000
const STEP_TIMEOUT_MS = 60000
const options = {
  routes: [],
  maxControlsPerRoute: 40,
  settleMs: 1200,
  runTimeoutSeconds: 2400,
  routeTimeoutSeconds: 90,
  failOnNew: false,
  keepScratch: false,
}
const argv = process.argv.slice(2)
for (let index = 0; index < argv.length; index += 1) {
  const flag = argv[index]
  const next = () => {
    const value = argv[index + 1]
    if (value === undefined) usage(`${flag} needs a value`)
    index += 1
    return value
  }
  switch (flag) {
    case '--route': options.routes.push(next()); break
    case '--max-controls-per-route': options.maxControlsPerRoute = Number(next()); break
    case '--settle-ms': options.settleMs = Number(next()); break
    case '--run-timeout-seconds': options.runTimeoutSeconds = Number(next()); break
    case '--route-timeout-seconds': options.routeTimeoutSeconds = Number(next()); break
    case '--fail-on-new': options.failOnNew = true; break
    case '--keep-scratch': options.keepScratch = true; break
    case '--help': console.log(USAGE); process.exit(0); break
    default:
      if (flag.startsWith('--')) usage(`unknown option ${flag}`)
      else usage(`unexpected argument ${flag}`)
  }
}
for (const [name, value] of [['--max-controls-per-route', options.maxControlsPerRoute], ['--settle-ms', options.settleMs], ['--run-timeout-seconds', options.runTimeoutSeconds], ['--route-timeout-seconds', options.routeTimeoutSeconds]]) {
  if (!Number.isFinite(value) || value <= 0) usage(`${name} must be a positive number`)
}

function usage(message) {
  console.error(`USAGE: ${message}`)
  console.error(USAGE)
  process.exit(2)
}

// --- route manifest --------------------------------------------------------
// One entry per `createAppRoutes()` path in frontend/src/routes/index.tsx. A
// startup guard compares this list with the route table and fails when a page was
// added without a manifest entry: a sweep that quietly misses a route is worse
// than no sweep.
const MISSING_GOAL = 'sweep-missing-goal'
const MISSING_CARD = 'sweep-missing-card'
const MISSING_ATTEMPT = 'sweep-missing-attempt'
const MISSING_REVIEW = 'sweep-missing-review'

const ROUTE_MANIFEST = [
  { key: '/', url: () => '/', seed: 'none' },
  { key: '/overview', url: () => '/overview', seed: 'none', note: 'route-level redirect to /' },
  { key: '/goals', url: () => '/goals', seed: 'none' },
  { key: '/goals/:goalId', url: () => `/goals/${MISSING_GOAL}`, seed: 'none', note: 'no goal is seeded: the placeholder id exercises the not-found read path' },
  { key: '/learning', url: () => '/learning', seed: 'none', note: 'application shell path; the workspace mounts here' },
  { key: '/materials', url: () => '/materials', seed: 'none' },
  { key: '/practice', url: () => '/practice', seed: 'none' },
  { key: '/notes', url: () => '/notes', seed: 'none' },
  { key: '/review', url: () => '/review', seed: 'none', note: 'route-level redirect to /' },
  { key: '/review/due/:cardId', url: () => `/review/due/${MISSING_CARD}`, seed: 'none', note: 'no due card is seeded: the placeholder id exercises the not-found read path' },
  { key: '/threads', url: () => '/threads', seed: 'none' },
  { key: '/threads/:threadId', url: (ids) => `/threads/${ids.threadId}`, seed: 'thread' },
  { key: '/threads/:threadId/map', url: (ids) => `/threads/${ids.threadId}/map`, seed: 'thread' },
  { key: '/upload', url: () => '/upload', seed: 'none' },
  { key: '/coach/now', url: () => '/coach/now', seed: 'none' },
  { key: '/analysis', url: () => '/analysis', seed: 'none' },
  { key: '/analysis/:documentId', url: (ids) => `/analysis/${ids.documentId}`, seed: 'document' },
  { key: '/read', url: () => '/read', seed: 'none', note: 'route-level redirect to /analysis' },
  { key: '/read/:documentId', url: (ids) => `/read/${ids.documentId}`, seed: 'document' },
  { key: '/read/:documentId/:unitId', url: (ids) => `/read/${ids.documentId}/${ids.unitId}`, seed: 'unit' },
  { key: '/reading', url: () => '/reading', seed: 'none', note: 'route-level redirect to /analysis' },
  { key: '/reading/:documentId', url: (ids) => `/reading/${ids.documentId}`, seed: 'document' },
  { key: '/reading/:documentId/:unitId', url: (ids) => `/reading/${ids.documentId}/${ids.unitId}`, seed: 'unit' },
  { key: '/recall', url: () => '/recall', seed: 'none', note: 'route-level redirect to /' },
  { key: '/recall/:documentId/:unitId', url: (ids) => `/recall/${ids.documentId}/${ids.unitId}`, seed: 'unit' },
  { key: '/history', url: () => '/history', seed: 'none', note: 'route-level redirect to /upload' },
  { key: '/history/:documentId', url: (ids) => `/history/${ids.documentId}`, seed: 'document' },
  { key: '/history/:documentId/:attemptId', url: (ids) => `/history/${ids.documentId}/${MISSING_ATTEMPT}`, seed: 'document', note: 'document is real; the attempt id is a placeholder that exercises the not-found read path' },
  { key: '/study', url: () => '/study', seed: 'none' },
  { key: '/study/:documentId', url: (ids) => `/study/${ids.documentId}`, seed: 'document' },
  { key: '/weakness', url: () => '/weakness', seed: 'none' },
  { key: '/weakness/document/:documentId', url: (ids) => `/weakness/document/${ids.documentId}`, seed: 'document' },
  { key: '/weakness/detail/:id', url: () => `/weakness/detail/${MISSING_REVIEW}`, seed: 'none', note: 'no ReviewTask is seeded: the placeholder id exercises the not-found read path' },
  { key: '/settings', url: () => '/settings', seed: 'none' },
  { key: '/*', url: () => '/sweep-unknown-route', seed: 'none', note: 'unknown path falls back to /' },
]

function paramsFor(routeEntry, ids) {
  const url = stripQuery(routeEntry.url(ids))
  const keyParts = routeEntry.key.split('/')
  const urlParts = url.split('/')
  if (keyParts.length !== urlParts.length) return {}
  const params = {}
  keyParts.forEach((part, index) => {
    if (part.startsWith(':')) params[part.slice(1)] = urlParts[index]
  })
  return params
}

/** Stable form of any URL: seeded ids and query strings replaced. */
function stableUrl(rawUrl, params) {
  const path = genericIdSegments(routeKey(stripQuery(rawUrl), params))
  return path || '/'
}


// An unknown --route is a usage error, checked before anything is started: a
// typo must fail loudly instead of sweeping nothing and reporting success.
const selectedRoutes = options.routes.map((key) => {
  const entry = ROUTE_MANIFEST.find((candidate) => candidate.key === key)
  if (!entry) {
    console.error(`USAGE: unknown route ${key}`)
    console.error(`known keys: ${ROUTE_MANIFEST.map((candidate) => candidate.key).join(' ')}`)
    process.exit(2)
  }
  return entry
})

// --- run identity and evidence --------------------------------------------
function candidateIdentity() {
  const read = (args) => {
    try {
      return execFileSync('git', args, {
        cwd: frontend,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim()
    } catch {
      return null
    }
  }
  const dirty = read(['status', '--porcelain'])
  return {
    sha: read(['rev-parse', 'HEAD']) ?? 'unknown',
    tree: read(['rev-parse', 'HEAD^{tree}']) ?? 'unknown',
    dirty: dirty === null || dirty.length > 0,
  }
}

const startedAt = new Date().toISOString()
const runId = startedAt.replace(/[:.]/g, '-')
const evidenceRoot = resolve(repo, '.logs/ui-sweep')
const evidence = resolve(evidenceRoot, runId)
const screensDir = resolve(evidence, 'screens')
await mkdir(screensDir, { recursive: true })
await mkdir(resolve(repo, '.logs/test-data'), { recursive: true })
const scratch = await mkdtemp(resolve(repo, '.logs/test-data/ui-sweep-'))
const dataDir = resolve(scratch, 'data')
const homeDir = resolve(scratch, 'home')

const children = []
const pending = new Map()
const browserProfiles = []
let socket = null
let counter = 0

function start(command, args, cwd, env = process.env) {
  const child = spawn(command, args, { cwd, env, stdio: ['ignore', 'pipe', 'pipe'] })
  child.output = ''
  child.stdout.on('data', (data) => { child.output += data })
  child.stderr.on('data', (data) => { child.output += data })
  child.on('error', (error) => { child.startError = error })
  children.push(child)
  return child
}

async function until(check, label, attempts = 400) {
  for (let index = 0; index < attempts; index += 1) {
    for (const child of children) {
      if (child.retired) continue
      if (child.startError || child.exitCode !== null || child.signalCode !== null) {
        throw new Error(`${label}: ${child.startError ?? child.output}`)
      }
    }
    const value = await check()
    if (value) return value
    await new Promise((done) => setTimeout(done, 100))
  }
  throw new Error(`Timed out: ${label}`)
}

async function portIsFree(port) {
  const server = createServer()
  try {
    await new Promise((done, reject) => {
      server.once('error', reject)
      server.listen(port, '127.0.0.1', done)
    })
    return true
  } catch {
    return false
  } finally {
    await new Promise((done) => server.close(done))
  }
}

async function freePort() {
  const server = createServer()
  await new Promise((done) => server.listen(0, '127.0.0.1', done))
  const port = server.address().port
  await new Promise((done) => server.close(done))
  return port
}

async function healthy(url) {
  try { return (await fetch(url, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) })).ok } catch { return false }
}

/** Race a promise against a deadline so one stuck step cannot stop the run. */
async function withTimeout(promise, ms, label) {
  let timer
  const deadline = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`${label} timed out after ${ms}ms`)), ms)
  })
  try {
    return await Promise.race([promise, deadline])
  } finally {
    clearTimeout(timer)
  }
}

/** Chromium: explicit CHROMIUM_BIN, then PATH names, then the Playwright cache. */
async function resolveChromium() {
  if (process.env.CHROMIUM_BIN) return process.env.CHROMIUM_BIN
  const pathEntries = (process.env.PATH ?? '').split(':').filter(Boolean)
  for (const name of ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']) {
    for (const entry of pathEntries) {
      const candidate = resolve(entry, name)
      if (existsSync(candidate)) return candidate
    }
  }
  const cache = resolve(process.env.HOME ?? '', '.cache/ms-playwright')
  if (existsSync(cache)) {
    for (const entry of await readdir(cache)) {
      if (!entry.startsWith('chromium-')) continue
      for (const relative of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const candidate = resolve(cache, entry, relative)
        if (existsSync(candidate)) return candidate
      }
    }
  }
  throw new Error('Chromium not found: set CHROMIUM_BIN to the executable')
}

// --- page helpers ----------------------------------------------------------
// Injected after every navigation. Kept in one string so the browser side is
// reviewable in one place; the identity and classification rules stay in Node.
const PAGE_HELPERS = `(() => {
  window.__swSelector = () => 'button, a[href], input:not([type="hidden"]), select, textarea, summary, [role="button"], [role="tab"], [role="menuitem"], [role="checkbox"], [role="switch"], [role="radio"], [contenteditable="true"]'
  window.__swFnv = (text) => {
    let hash = 0x811c9dc5
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index)
      hash = Math.imul(hash, 0x01000193) >>> 0
    }
    return hash.toString(16).padStart(8, '0')
  }
  window.__swVisible = (el) => {
    const rect = el.getBoundingClientRect()
    if (rect.width < 1 || rect.height < 1) return false
    const style = getComputedStyle(el)
    return style.visibility !== 'hidden' && style.display !== 'none' && Number(style.opacity || 1) > 0.1
  }
  window.__swName = (el) => {
    const aria = (el.getAttribute('aria-label') || '').trim()
    if (aria) return aria
    const labelled = el.getAttribute('aria-labelledby')
    if (labelled) {
      const text = labelled.split(/\\s+/).map((id) => (document.getElementById(id) || {}).textContent || '').join(' ').trim()
      if (text) return text
    }
    const own = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim()
    if (own) return own
    const fallback = el.getAttribute('title') || el.getAttribute('placeholder') || el.value || ''
    return String(fallback).replace(/\\s+/g, ' ').trim()
  }
  window.__swElements = () => Array.from(document.querySelectorAll(window.__swSelector())).filter(window.__swVisible)
  window.__swDescribe = () => {
    const seen = new Map()
    return window.__swElements().map((el) => {
      const role = el.getAttribute('role') || el.tagName.toLowerCase()
      const name = window.__swName(el)
      const pair = role + '\\u0000' + name
      const index = seen.get(pair) || 0
      seen.set(pair, index + 1)
      return {
        role,
        name,
        index,
        tag: el.tagName.toLowerCase(),
        type: (el.getAttribute('type') || '').toLowerCase(),
        testId: el.getAttribute('data-testid'),
        disabled: Boolean(el.disabled) || el.getAttribute('aria-disabled') === 'true',
      }
    })
  }
  // Workspace tabs: an "open in the workspace" control adds a tab whose visible
  // title is identical to the one already open ("阅读"). Without the tab count and
  // the active tab's identity in the signature, opening real content looked like
  // no response at all.
  window.__swWorkspaceTabs = () => {
    const tabs = Array.from(document.querySelectorAll('[data-testid^="workspace-tab-tab_"]'))
    const active = tabs.find((tab) => tab.getAttribute('aria-selected') === 'true')
    return tabs.length + ':' + (active ? active.getAttribute('data-testid') || '' : '')
  }
  window.__swState = () => {
    const described = window.__swDescribe()
    const controlState = described.map((c) => [c.disabled, c.testId || c.name].join('~')).join('|')
    const workspaceTabs = window.__swWorkspaceTabs()
    const scrolled = String(Math.round(window.scrollY))
    const focus = (document.activeElement || {}).tagName
      ? document.activeElement.tagName + ':' + (window.__swName(document.activeElement) || '').slice(0, 30)
      : ''
    const look = [
      document.documentElement.getAttribute('data-theme') || '',
      document.documentElement.className,
      document.body.className,
      getComputedStyle(document.body).backgroundColor,
      getComputedStyle(document.documentElement).getPropertyValue('--background'),
    ].join('|')
    return window.__swFnv(document.body.innerText + '\\u0000' + described.length + '\\u0000' + controlState + '\\u0000' + workspaceTabs + '\\u0000' + scrolled + '\\u0000' + look + '\\u0000' + focus)
  }
  window.__swText = () => document.body.innerText
  window.__swAlerts = () => Array.from(document.querySelectorAll('[role="alert"]'))
    .map((el) => (el.innerText || '').replace(/\\s+/g, ' ').trim())
    .filter(Boolean)
  window.__swClickDescriptor = (descriptor) => {
    const elements = window.__swElements()
    const described = window.__swDescribe()
    for (let index = 0; index < described.length; index += 1) {
      const candidate = described[index]
      if (candidate.role === descriptor.role && candidate.name === descriptor.name && candidate.index === descriptor.index) {
        const el = elements[index]
        try { el.scrollIntoView({ block: 'center' }) } catch (error) { /* detached */ }
        el.click()
        return {
          found: true,
          tag: candidate.tag,
          disabled: candidate.disabled,
          ariaChecked: el.getAttribute('aria-checked'),
          ariaPressed: el.getAttribute('aria-pressed'),
          ariaSelected: el.getAttribute('aria-selected'),
          checked: Boolean(el.checked),
          href: el.tagName.toLowerCase() === 'a' ? el.href : null,
        }
      }
    }
    return { found: false }
  }
  window.__swClippedRect = (el) => {
    const rect = el.getBoundingClientRect()
    const box = { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom }
    for (let node = el.parentElement; node && node !== document.body; node = node.parentElement) {
      const style = getComputedStyle(node)
      if (!/(hidden|auto|scroll|clip)/.test(style.overflow + style.overflowX + style.overflowY)) continue
      const outer = node.getBoundingClientRect()
      box.left = Math.max(box.left, outer.left)
      box.top = Math.max(box.top, outer.top)
      box.right = Math.min(box.right, outer.right)
      box.bottom = Math.min(box.bottom, outer.bottom)
      if (box.right <= box.left || box.bottom <= box.top) return null
    }
    return box
  }
  window.__swLayout = () => {
    const issues = []
    const viewport = window.innerWidth || document.documentElement.clientWidth
    const scrollWidth = document.documentElement.scrollWidth
    if (scrollWidth > viewport + 1) {
      const offenders = Array.from(document.querySelectorAll('body *')).filter((el) => {
        const rect = el.getBoundingClientRect()
        return rect.width > 0 && rect.height > 0 && rect.right > viewport + 1
      }).slice(0, 3).map((el) => el.tagName.toLowerCase() + ' "' + (el.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 30) + '"')
      issues.push({ code: 'overflow', detail: 'scrollWidth ' + scrollWidth + ' > viewport ' + viewport + '; ' + offenders.join(' ; ') })
    }
    // Clipping: only elements that own text directly, so the scan does not walk
    // every wrapper on a long list page.
    const clipping = []
    const textNodes = Array.from(document.querySelectorAll('p, span, div, label, td, th, li, h1, h2, h3, button, a')).slice(0, 600)
    for (const el of textNodes) {
      if (clipping.length >= 3) break
      if (!el.firstChild || el.firstChild.nodeType !== 3) continue
      const text = (el.textContent || '').replace(/\\s+/g, ' ').trim()
      if (text.length < 4) continue
      if (!window.__swVisible(el)) continue
      const style = getComputedStyle(el)
      if (!/hidden|clip/.test(style.overflow + style.overflowX)) continue
      if (el.scrollWidth <= el.clientWidth + 2) continue
      if (el.getAttribute('title') || el.getAttribute('aria-label')) continue
      if (el.clientWidth <= 4 || el.clientHeight <= 4) continue
      clipping.push({ code: 'clipping', detail: el.tagName.toLowerCase() + ' "' + text.slice(0, 40) + '" clientWidth ' + el.clientWidth + ' < scrollWidth ' + el.scrollWidth })
    }
    issues.push(...clipping)
    const candidates = Array.from(document.querySelectorAll('h1, h2, h3, [role="alert"], button, a[href]'))
      .filter(window.__swVisible).slice(0, 80)
    const overlaps = []
    for (let outer = 0; outer < candidates.length && overlaps.length < 3; outer += 1) {
      for (let inner = outer + 1; inner < candidates.length && overlaps.length < 3; inner += 1) {
        const a = candidates[outer]
        const b = candidates[inner]
        if (a.contains(b) || b.contains(a)) continue
        // A modal over the page behind it is normal. Two boxes only overlap
        // suspiciously when they share a stacking context.
        if (a.offsetParent !== b.offsetParent) continue
        const ra = window.__swClippedRect(a)
        const rb = window.__swClippedRect(b)
        // A control scrolled out of its container still has a box; comparing raw
        // client rects reported the sidebar's off-screen list items as overlapping
        // the pinned navigation. Only the visible part of each control can overlap.
        if (!ra || !rb) continue
        if (ra.right - ra.left < 6 || ra.bottom - ra.top < 6 || rb.right - rb.left < 6 || rb.bottom - rb.top < 6) continue
        const width = Math.max(0, Math.min(ra.right, rb.right) - Math.max(ra.left, rb.left))
        const height = Math.max(0, Math.min(ra.bottom, rb.bottom) - Math.max(ra.top, rb.top))
        const area = width * height
        if (area <= 0) continue
        const smaller = Math.min((ra.right - ra.left) * (ra.bottom - ra.top), (rb.right - rb.left) * (rb.bottom - rb.top))
        if (smaller <= 0 || area / smaller < 0.6) continue
        overlaps.push({
          code: 'overlap',
          detail: a.tagName.toLowerCase() + '("' + (a.textContent || '').trim().slice(0, 20) + '") over '
            + b.tagName.toLowerCase() + '("' + (b.textContent || '').trim().slice(0, 20) + '") '
            + Math.round((area / smaller) * 100) + '%',
        })
      }
    }
    issues.push(...overlaps)
    return { issues, scrollWidth, viewport }
  }
  return true
})()`

// --- CDP plumbing ----------------------------------------------------------
function call(method, params = {}) {
  return new Promise((done, reject) => {
    const id = ++counter
    const timer = setTimeout(() => {
      pending.delete(id)
      reject(new Error(`DevTools timeout: ${method}`))
    }, 20000)
    pending.set(id, { done, reject, timer })
    socket.send(JSON.stringify({ id, method, params }))
  })
}

async function evaluate(expression) {
  const result = await call('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
  if (result.exceptionDetails) {
    throw new Error(`evaluate failed: ${JSON.stringify(result.exceptionDetails.exception?.description ?? result.exceptionDetails.text)}`)
  }
  return result.result.value
}

/** evaluate that tolerates a navigation tearing down the execution context. */
async function evaluateSafe(expression) {
  try {
    return await evaluate(expression)
  } catch {
    return null
  }
}

async function installHelpers() {
  await evaluate(PAGE_HELPERS)
}

async function navigate(url) {
  await call('Page.navigate', { url })
  await until(
    async () => (await evaluateSafe('document.readyState')) === 'complete',
    `navigate ${url}`,
    200,
  )
  // A lazy route chunk renders after `readyState` is complete. Without this the
  // sweep would enumerate the shell and report every real control as absent.
  await new Promise((done) => setTimeout(done, 300))
  await installHelpers()
  // The app persists view preferences (collapsed sidebar, last workspace tab) in
  // localStorage. Carrying them from the previous click hides whole regions from
  // the next route and reads like "the control disappeared". Every route starts
  // from first-run defaults instead.
  const persisted = await evaluateSafe(
    '(() => { const had = localStorage.length + sessionStorage.length; if (had > 0) { localStorage.clear(); sessionStorage.clear() } return had })()',
  )
  if (typeof persisted === 'number' && persisted > 0) {
    await call('Page.reload')
    await until(
      async () => (await evaluateSafe('document.readyState')) === 'complete',
      `reload ${url}`,
      200,
    )
    await new Promise((done) => setTimeout(done, 300))
    await installHelpers()
  }
}

/** Signature of the visible state; null while a navigation or an API read is in flight. */
async function readSignature() {
  const ready = await evaluateSafe('document.readyState')
  if (ready !== 'complete') return null
  // Async content can land after two equal reads. Waiting for the app's own
  // requests to finish is what keeps enumeration and clicking on one page state.
  if (inFlight.size > 0) return null
  const present = await evaluateSafe('typeof window.__swState === "function"')
  if (!present) {
    await evaluateSafe(PAGE_HELPERS)
    return null
  }
  return evaluateSafe('window.__swState()')
}

/** Wait until two consecutive reads agree, or the budget runs out. */
async function settle(label, timeoutMs = options.settleMs) {
  const startedAt = Date.now()
  let previous = null
  let stable = 0
  while (Date.now() - startedAt < timeoutMs) {
    const signature = await readSignature()
    if (signature !== null && signature === previous) stable += 1
    else stable = 0
    if (stable >= 2) return { signature, timedOut: false }
    previous = signature
    await new Promise((done) => setTimeout(done, 100))
  }
  return { signature: previous, timedOut: true }
}

// --- event buffers ---------------------------------------------------------
const consoleErrors = []
const pageErrors = []
const requests = new Map()
const inFlight = new Set()
const responses = []
const eventMarks = { consoleErrors: 0, pageErrors: 0, responses: 0 }

function markEvents() {
  eventMarks.consoleErrors = consoleErrors.length
  eventMarks.pageErrors = pageErrors.length
  eventMarks.responses = responses.length
}

function eventsSinceMark() {
  return {
    consoleErrors: consoleErrors.slice(eventMarks.consoleErrors, eventMarks.consoleErrors + 3),
    pageErrors: pageErrors.slice(eventMarks.pageErrors, eventMarks.pageErrors + 3),
    responses: responses.slice(eventMarks.responses),
  }
}

/** A click that wrote through DELETE/merge/hide leaves the seeded data gone. */
function isDestructive(responses) {
  return responses.some((response) => response.status >= 200 && response.status < 300
    && (response.method === 'DELETE' || /delete|remove|hide|merge|reprocess/i.test(response.url)))
}

// --- HTTP seeding ----------------------------------------------------------
let api = null
const ids = { documentId: null, unitId: null, threadId: null }

async function apiJson(path, init = {}) {
  const response = await fetch(`${api}${path}`, { ...init, signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) })
  const text = await response.text()
  if (!response.ok) throw new Error(`${init.method ?? 'GET'} ${path} -> ${response.status} ${text.slice(0, 300)}`)
  return text ? JSON.parse(text) : {}
}

const SAMPLE_MD = `# Active recall

Spacing and retrieval practice are the two levers this workspace exercises.

## Why it works

Retrieving an answer strengthens the path used to retrieve it next time.

## How to practise

Answer from memory before checking the source, then space the next review out.
`

/** Upload, organize and start learning. The only way parameterised routes get real ids. */
async function seed(label) {
  const form = new FormData()
  form.append('file', new Blob([SAMPLE_MD], { type: 'text/markdown' }), 'sweep-sample.md')
  const upload = await apiJson('/api/documents/upload', { method: 'POST', body: form })
  if (!upload.documentId) throw new Error(`seed (${label}): upload returned no documentId`)
  ids.documentId = upload.documentId
  await apiJson(`/api/documents/${ids.documentId}/generate-learning-units`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({}),
  })
  const units = await apiJson(`/api/documents/${ids.documentId}/learning-units`)
  ids.unitId = units.units?.[0]?.id ?? null
  if (!ids.unitId) throw new Error(`seed (${label}): the uploaded document produced no learning unit`)
  const unit = units.units[0]
  const created = await apiJson('/api/study-threads', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({
      idempotencyKey: `ui-sweep-${label}-${Date.now()}`,
      title: unit.title,
      problemStatement: unit.summary || unit.title,
      sourceRef: { documentId: ids.documentId, learningUnitId: ids.unitId },
    }),
  })
  ids.threadId = created.bundle?.thread?.id ?? null
  if (!ids.threadId) throw new Error(`seed (${label}): thread creation returned no id`)
  return { ...ids }
}

/** True while every seeded id still resolves through public HTTP. */
async function seedAlive() {
  for (const [name, path] of [
    ['documentId', ids.documentId ? `/api/documents/${ids.documentId}` : null],
    ['threadId', ids.threadId ? `/api/study-threads/${ids.threadId}` : null],
  ]) {
    if (!path) return false
    try {
      const response = await fetch(`${api}${path}`, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) })
      if (!response.ok) return false
    } catch {
      return false
    }
  }
  if (!ids.unitId) return false
  try {
    const units = await apiJson(`/api/documents/${ids.documentId}/learning-units`)
    if (!units.units?.some((unit) => unit.id === ids.unitId)) return false
  } catch {
    return false
  }
  return true
}

// --- text delta ------------------------------------------------------------
function textLines(text) {
  return String(text ?? '')
    .split('\n')
    .map((line) => line.replace(/\s+/g, ' ').trim())
    .filter(Boolean)
}

/** Short, readable difference: at most four lines each way, 140 chars per line. */
function textDelta(before, after) {
  const beforeLines = new Set(textLines(before))
  const afterLines = new Set(textLines(after))
  const clip = (line) => (line.length > 140 ? `${line.slice(0, 137)}...` : line)
  return {
    added: [...afterLines].filter((line) => !beforeLines.has(line)).slice(0, 4).map(clip),
    removed: [...beforeLines].filter((line) => !afterLines.has(line)).slice(0, 4).map(clip),
  }
}

// --- screenshots -----------------------------------------------------------
function routeSlug(key) {
  const slug = key.replace(/^\//, '').replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '')
  return slug || 'root'
}

function controlSlug(base, name) {
  const readable = String(name ?? '').replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 24)
  const stable = String(base ?? '').replace(/[^a-zA-Z0-9]+/g, '-').slice(0, 24)
  return `${readable || 'control'}-${stable || 'x'}`
}

async function screenshot(relativePath) {
  const { data } = await call('Page.captureScreenshot', { format: 'png' })
  const absolute = resolve(evidence, relativePath)
  await mkdir(dirname(absolute), { recursive: true })
  await writeFile(absolute, Buffer.from(data, 'base64'))
  return relativePath
}

// --- the sweep -------------------------------------------------------------
const layoutCache = new Map()

/** One string for "which controls exist right now", to notice a set that shrank too. */
function controlListKey(described) {
  return described.map((control) => `${control.role}|${control.name}|${control.index}`).join('\n')
}

/** Path, query and hash of an absolute URL, for same-page comparisons. */
function pagePart(url) {
  try {
    const parsed = new URL(url)
    return `${parsed.pathname}${parsed.search}${parsed.hash}`
  } catch {
    return ''
  }
}

/** Find and click a described control, allowing one re-render between locate attempts. */
async function clickWithRetry(descriptor) {
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const result = await evaluateSafe(`window.__swClickDescriptor(${JSON.stringify(descriptor)})`)
    if (result?.found) return result
    await new Promise((done) => setTimeout(done, 300))
  }
  return { found: false }
}

async function layoutFor(signature) {
  if (signature && layoutCache.has(signature)) return layoutCache.get(signature)
  const layout = (await evaluateSafe('window.__swLayout ? window.__swLayout() : { issues: [] }')) ?? { issues: [] }
  const issues = layout.issues ?? []
  if (signature) layoutCache.set(signature, issues)
  return issues
}

/**
 * Issues a click introduced.
 *
 * A route that is already clipped or narrow has those problems before any click;
 * attributing them to every control would bury the real ones. The baseline is
 * recorded once per route instead.
 */
function layoutDelta(after, baseline) {
  const known = new Set((baseline ?? []).map((issue) => `${issue.code}|${issue.detail}`))
  return (after ?? [])
    .filter((issue) => issue.code === 'overflow' || issue.code === 'overlap')
    .filter((issue) => !known.has(`${issue.code}|${issue.detail}`))
}

/** Click one descriptor after replaying `chain` (the controls that reveal it). */
async function observe({ routeEntry, params, chain, target, sequence, baselineLayout, reload = true }) {
  const routeKeyName = routeEntry.key
  const stepStartedAt = Date.now()
  // Reload only when the previous click left the page changed. Clicking in place
  // keeps the enumerated state and the clicked state the same page load, which is
  // what removes the "it was there when listed, gone when clicked" race; it also
  // stops paying a full reload for a control that changes nothing.
  if (reload || chain.length > 0) {
    await navigate(`${web}${routeEntry.url(ids)}`)
    await settle(`route ${routeKeyName}`, options.settleMs * 2)
    for (const opener of chain) {
      if (!(await clickWithRetry(opener))) {
        return { status: 'unreachable', note: 'the opening control was not present on the reloaded page' }
      }
      await settle(`replay opener for ${routeKeyName}`)
    }
  }

  const before = {
    rawLocation: await evaluate('location.pathname + location.search + location.hash'),
    signature: await evaluateSafe('window.__swState()'),
    text: await evaluateSafe('window.__swText()'),
    alerts: (await evaluateSafe('window.__swAlerts ? window.__swAlerts() : []')) ?? [],
    controls: controlListKey((await evaluateSafe('window.__swDescribe ? window.__swDescribe() : []')) ?? []),
  }
  markEvents()
  const clicked = await clickWithRetry(target)
  if (!clicked?.found) {
    return { status: 'unreachable', note: 'the control was not present on the reloaded page (the page re-rendered between enumeration and click)' }
  }
  const settled = await settle(`click on ${routeKeyName}`)
  const after = {
    rawLocation: await evaluateSafe('location.pathname + location.search + location.hash') ?? '',
    signature: await evaluateSafe('window.__swState()'),
    text: (await evaluateSafe('window.__swText()')) ?? '',
  }
  const afterControls = (await evaluateSafe('window.__swDescribe ? window.__swDescribe() : []')) ?? []
  const alertsAfter = (await evaluateSafe('window.__swAlerts ? window.__swAlerts() : []')) ?? []
  // `[role=alert]` is page-wide: only an alert that appeared with this click is
  // evidence about this control.
  const addedAlerts = alertsAfter.filter((text) => !before.alerts.includes(text))
  const events = eventsSinceMark()
  const layoutIssues = layoutDelta(await layoutFor(after.signature), baselineLayout)
  const relative = ['screens', routeSlug(routeKeyName), `${String(sequence).padStart(3, '0')}-${controlSlug(target.testId ?? target.role, target.name)}.png`].join('/')
  const shot = await screenshot(relative).catch(() => null)

  const failedResponses = events.responses
    .filter((response) => response.status >= 400
      || (response.status === 0 && String(response.url ?? '').includes('/api/')))
    .map((response) => ({
      method: response.method,
      url: stableUrl(response.url, params),
      status: response.status,
    }))
  const destructive = isDestructive(events.responses)
  const delta = textDelta(before.text, after.text)
  // Clicking a control that is already active, or a link to the page you are on,
  // cannot change anything; that is not a defect and must not land in `no-response`.
  const alreadyActive = clicked.ariaChecked === 'true'
    || clicked.ariaPressed === 'true'
    || clicked.ariaSelected === 'true'
    || clicked.checked === true
  const alreadyThere = typeof clicked.href === 'string' && clicked.href.length > 0
    && pagePart(clicked.href) === pagePart(`${web}${before.rawLocation}`)
  const outcome = classifyOutcome({
    enabled: !clicked.disabled && !alreadyActive && !alreadyThere,
    stateChanged: Boolean(before.signature) && before.signature !== after.signature,
    locationChanged: before.rawLocation !== after.rawLocation,
    alerts: addedAlerts,
    consoleErrors: events.consoleErrors,
    pageErrors: events.pageErrors,
    failedResponses,
    added: delta.added,
    removed: delta.removed,
    layoutIssues,
  })

  const controlsChanged = controlListKey(afterControls) !== before.controls
  return {
    status: 'clicked',
    before: { location: stableUrl(before.rawLocation, params), signature: before.signature },
    after: { location: stableUrl(after.rawLocation, params), signature: after.signature },
    locationChanged: before.rawLocation !== after.rawLocation,
    controlsChanged,
    alerts: addedAlerts,
    alertsAfter,
    consoleErrors: events.consoleErrors,
    pageErrors: events.pageErrors,
    failedResponses,
    delta,
    layoutIssues,
    category: outcome.category,
    signals: outcome.signals,
    screenshot: shot,
    settledTimedOut: settled.timedOut,
    destructive,
    durationMs: Date.now() - stepStartedAt,
    note: alreadyActive
      ? 'already active before the click: no change expected'
      : alreadyThere
        ? 'the link points at the current page: no change expected'
        : null,
  }
}

let stopping = false
let timedOut = false
const stopTimer = setTimeout(() => {
  stopping = true
  timedOut = true
}, options.runTimeoutSeconds * 1000)

function stop() {
  stopping = true
}

const routesReport = []
const controls = []
let globalSequence = 0
let web = null
let apiUrl = null

try {
  await mkdir(dataDir, { recursive: true })
  await mkdir(homeDir, { recursive: true })

  // Guard: the manifest must cover every registered path.
  const routeSource = await readFile(resolve(frontend, 'src/routes/app-routes.tsx'), 'utf8')
  const registered = registeredRoutePaths(routeSource)
  const manifestKeys = new Set(ROUTE_MANIFEST.map((entry) => entry.key))
  const uncovered = registered.filter((path) => !manifestKeys.has(path))
  if (uncovered.length > 0) {
    throw new Error(
      `the route manifest does not cover ${uncovered.join(', ')}; add the route to ROUTE_MANIFEST before sweeping`,
    )
  }

  const selected = selectedRoutes.length > 0 ? selectedRoutes : ROUTE_MANIFEST

  const apiPort = await freePort()
  apiUrl = `http://127.0.0.1:${apiPort}`
  api = apiUrl
  const backendEnv = { ...process.env }
  for (const key of [
    'ZHIFAN_DESKTOP_MODE', 'ZHIFAN_DSH_BIN', 'ZHIFAN_MCP_CONFIG',
    'DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'DEEPSEEK_MODEL',
    'ZHIFAN_LLM_API_KEY', 'ZHIFAN_LLM_BASE_URL', 'ZHIFAN_LLM_MODEL', 'OPENAI_API_KEY',
  ]) delete backendEnv[key]
  start(
    'bash',
    ['scripts/backend-python.sh', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(apiPort), '--log-level', 'warning'],
    repo,
    { ...backendEnv, HOME: homeDir, ZHIFAN_IPC_DATA_DIR: dataDir, ZHIFAN_LLM_ENABLED: '0' },
  )
  await until(() => healthy(`${api}/health`), 'isolated backend')

  // Vite only on an origin the backend's CORS list allows: 4173, 5173 and 5174.
  // 5173 stays reserved for manual acceptance, so the fallback is 5174. Another
  // run may hold 4173; that is exactly when the wrong port would look like a
  // broken app instead of a misconfigured origin.
  const webPorts = [4173, 5174]
  let webPort = null
  for (const candidate of webPorts) {
    if (await portIsFree(candidate)) { webPort = candidate; break }
  }
  if (!webPort) throw new Error(`no free CORS-allowed UI port (${webPorts.join(' / ')})`)
  web = `http://127.0.0.1:${webPort}`
  start(
    process.execPath,
    ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'],
    frontend,
    { ...process.env, VITE_API_BASE_URL: api },
  )
  await until(() => healthy(web), 'Vite frontend')

  const profile = await mkdtemp(resolve(tmpdir(), 'zhifan-ui-sweep-chromium-'))
  browserProfiles.push(profile)
  const chrome = start(
    await resolveChromium(),
    [
      '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
      '--window-size=1440,900', '--remote-debugging-port=0',
      `--user-data-dir=${profile}`, 'about:blank',
    ],
    frontend,
  )
  const endpoint = await until(
    () => chrome.output.match(/DevTools listening on (ws:\/\/[^\s]+)/)?.[1],
    'Chromium DevTools',
  )
  const tabs = await (await fetch(`http://${new URL(endpoint).host}/json/list`)).json()
  socket = new WebSocket(tabs.find((tab) => tab.type === 'page').webSocketDebuggerUrl)
  await new Promise((done, reject) => { socket.onopen = done; socket.onerror = reject })
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data)
    if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') {
      const text = message.params.args.map((arg) => arg.value ?? arg.description ?? arg.type).join(' ')
      if (text) consoleErrors.push(text.slice(0, 300))
    }
    if (message.method === 'Runtime.exceptionThrown') {
      const details = message.params.exceptionDetails
      pageErrors.push(String(details.exception?.description ?? details.text ?? 'exception').slice(0, 300))
    }
    if (message.method === 'Network.requestWillBeSent') {
      requests.set(message.params.requestId, {
        method: message.params.request.method,
        url: message.params.request.url,
      })
      if (String(message.params.request.url).includes('/api/')) inFlight.add(message.params.requestId)
    }
    if (message.method === 'Network.loadingFinished' || message.method === 'Network.loadingFailed') {
      inFlight.delete(message.params.requestId)
    }
    if (message.method === 'Network.responseReceived') {
      const request = requests.get(message.params.requestId) ?? {}
      responses.push({
        method: request.method ?? 'GET',
        url: message.params.response.url,
        status: message.params.response.status,
      })
    }
    if (message.method === 'Network.loadingFailed') {
      const request = requests.get(message.params.requestId) ?? {}
      const aborted = /ERR_ABORTED/i.test(String(message.params.errorText ?? ''))
      // A navigation canceling an in-flight read is not the app failing.
      if (!aborted) {
        responses.push({ method: request.method ?? 'GET', url: request.url ?? '', status: 0, failed: true })
      }
    }
    if (pending.has(message.id)) {
      const { done, reject, timer } = pending.get(message.id)
      clearTimeout(timer)
      pending.delete(message.id)
      if (message.error) reject(new Error(JSON.stringify(message.error)))
      else done(message.result)
    }
  }
  await call('Page.enable')
  await call('Runtime.enable')
  await call('Network.enable')
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1440, height: 900, deviceScaleFactor: 1, mobile: false,
  })

  // The page, not this process, has to reach the backend. A wrong port here shows
  // up as "无法连接本地后端服务" on every screen, which would be reported as a
  // product defect instead of the environment mistake it is.
  await navigate(`${web}/`)
  const reachable = await evaluateSafe(`fetch(${JSON.stringify(`${api}/health`)}).then((r) => r.ok).catch(() => false)`)
  if (reachable !== true) {
    throw new Error(`the page on ${web} cannot reach ${api}/health: check the CORS origin list before sweeping`)
  }

  const seeded = await seed('initial')
  console.log(`seeded document=${seeded.documentId} unit=${seeded.unitId} thread=${seeded.threadId}`)

  for (const routeEntry of selected) {
    if (stopping) break
    const routeStartedAt = Date.now()
    const params = paramsFor(routeEntry, ids)
    const url = routeEntry.url(ids)
    const routeReport = {
      key: routeEntry.key,
      url: stableUrl(url, params),
      seed: routeEntry.seed,
      note: routeEntry.note ?? null,
      status: 'swept',
      screenshot: null,
    }
    try {
      let seedStillThere = false
      try {
        seedStillThere = await withTimeout(seedAlive(), STEP_TIMEOUT_MS, 'seed aliveness check')
      } catch {
        seedStillThere = false
      }
      if (!seedStillThere) {
        await withTimeout(seed(`reseed-${routeSlug(routeEntry.key)}`), STEP_TIMEOUT_MS, 'reseed')
        routeReport.note = [routeReport.note, 'seeded data was gone before this route; re-seeded'].filter(Boolean).join('; ')
      }
      await navigate(`${web}${url}`)
      await settle(routeEntry.key, options.settleMs * 2)
      const loaded = await evaluateSafe('window.__swDescribe ? window.__swDescribe() : null')
      if (!loaded) throw new Error('the page did not finish loading')
      routeReport.screenshot = await screenshot(`screens/${routeSlug(routeEntry.key)}/000-route.png`).catch(() => null)

      const baselineLayout = await layoutFor(await evaluateSafe('window.__swState()'))
      routeReport.layoutIssues = baselineLayout

      const initialKeys = new Set()
      const discovered = loaded.map((descriptor) => ({
        descriptor,
        identity: controlId({
          routeKey: routeEntry.key,
          testId: descriptor.testId,
          role: descriptor.role,
          name: descriptor.name,
          index: descriptor.index,
        }),
      }))
      for (const entry of discovered) initialKeys.add(entry.identity.base)

      const sweepTarget = async (entry, chain, sequence, opener, reload = true) => {
        globalSequence += 1
        const identity = controlId({
          routeKey: routeEntry.key,
          opener,
          testId: entry.descriptor.testId,
          role: entry.descriptor.role,
          name: entry.descriptor.name,
          index: entry.descriptor.index,
        })
        const record = {
          id: identity.id,
          route: routeEntry.key,
          role: entry.descriptor.role,
          name: entry.descriptor.name,
          testId: entry.descriptor.testId ?? null,
          tag: entry.descriptor.tag,
          source: identity.source,
          opener: opener ?? null,
          status: 'clicked',
          category: null,
          signals: [],
        }
        const guard = guardReason(entry.descriptor)
        if (guard) {
          controls.push({ ...record, status: 'skipped-guarded', guard, note: guard.reason })
          return { appeared: [], pageDirty: reload }
        }
        if (entry.descriptor.disabled) {
          controls.push({ ...record, status: 'disabled', note: 'the control is disabled in this state' })
          return { appeared: [], pageDirty: reload }
        }
        let observed
        try {
          observed = await withTimeout(
            observe({ routeEntry, params, chain, target: entry.descriptor, sequence, baselineLayout, reload }),
            STEP_TIMEOUT_MS,
            `click on ${routeEntry.key} ${entry.descriptor.role} ${entry.descriptor.name}`,
          )
        } catch (error) {
          controls.push({
            ...record,
            status: 'error',
            note: `the click step did not finish: ${error.message ?? error}`,
          })
          return { appeared: [], pageDirty: true }
        }
        if (observed.status !== 'clicked') {
          controls.push({ ...record, status: observed.status, note: observed.note })
          return { appeared: [], pageDirty: true }
        }
        const appeared = (observed.after?.signature
          ? await evaluateSafe('window.__swDescribe ? window.__swDescribe() : []')
          : []) ?? []
        const newEntries = appeared
          .filter((descriptor) => !initialKeys.has(controlId({
            routeKey: routeEntry.key,
            testId: descriptor.testId,
            role: descriptor.role,
            name: descriptor.name,
            index: descriptor.index,
          }).base))
          .map((descriptor) => ({
            descriptor,
            identity: controlId({
              routeKey: routeEntry.key,
              testId: descriptor.testId,
              role: descriptor.role,
              name: descriptor.name,
              index: descriptor.index,
            }),
          }))
        controls.push({ ...record, ...observed, appearedControls: newEntries.length })
        // A delete/merge leaves the seeded data gone: rebuild before the next click
        // so the rest of the route is not measured against a broken page.
        if (observed.destructive) await seed(`after-${routeSlug(routeEntry.key)}`)
        return {
          appeared: newEntries,
          locationChanged: observed.locationChanged,
          pageDirty: observed.locationChanged || observed.controlsChanged || newEntries.length > 0 || Boolean(observed.destructive),
        }
      }

      const topLevel = discovered.slice(0, options.maxControlsPerRoute)
      const appearedByOpener = []
      let sequence = 0
      let pageDirty = false
      for (const entry of topLevel) {
        if (stopping) break
        if (Date.now() - routeStartedAt > options.routeTimeoutSeconds * 1000) {
          routeReport.status = 'timeout'
          routeReport.note = [routeReport.note, `route timeout after ${options.routeTimeoutSeconds}s; the rest of this route was not clicked`].filter(Boolean).join('; ')
          break
        }
        sequence += 1
        const result = await sweepTarget(entry, [], sequence, null, pageDirty)
        pageDirty = result.pageDirty
        // A dialog or panel reveals controls in place. A link that navigated away
        // revealed the next page's controls, which this sweep visits on its own
        // route; treating those as nested would click the sidebar once per link.
        if (result.appeared.length > 0 && result.locationChanged === false) {
          appearedByOpener.push({ entry, appeared: result.appeared })
        }
      }
      routeReport.controlsDiscovered = loaded.length
      routeReport.controlsSwept = Math.min(topLevel.length, sequence)

      // One nested level: controls that only exist inside a state another control
      // opens (dialogs, panes). Bounded, because each replay costs a reload.
      for (const { entry, appeared } of appearedByOpener.slice(0, 3)) {
        if (stopping) break
        if (Date.now() - routeStartedAt > options.routeTimeoutSeconds * 1000) break
        const openerId = controlId({
          routeKey: routeEntry.key,
          testId: entry.descriptor.testId,
          role: entry.descriptor.role,
          name: entry.descriptor.name,
          index: entry.descriptor.index,
        }).base
        for (const nested of appeared.slice(0, 8)) {
          if (stopping) break
          sequence += 1
          await sweepTarget(nested, [entry.descriptor], sequence, openerId)
        }
      }
    } catch (error) {
      routeReport.status = 'failed'
      routeReport.note = [routeReport.note, String(error.message ?? error)].filter(Boolean).join('; ')
      console.error(`route ${routeEntry.key} failed: ${error.message ?? error}`)
    }
    routeReport.durationMs = Date.now() - routeStartedAt
    routesReport.push(routeReport)
    const totals = summarize({ routes: routesReport, controls })
    console.log(
      `route ${routeEntry.key}: ${routeReport.controlsSwept ?? 0}/${routeReport.controlsDiscovered ?? 0} swept`
      + ` (running: ${totals.clicked} clicked, ${totals.categories['no-response']} no-response,`
      + ` ${totals.categories['error-unreadable']} error-unreadable,`
      + ` ${totals.categories['layout-suspicious']} layout-suspicious,`
      + ` ${totals.categories['needs-provider']} needs-provider)`,
    )
  }
} catch (error) {
  console.error(`FAILED: ${error.message ?? error}`)
  process.exitCode = 1
} finally {
  clearTimeout(stopTimer)
  try { socket?.close() } catch { /* ignore */ }
  for (const { timer } of pending.values()) clearTimeout(timer)
  pending.clear()
  for (const child of children) {
    if (child.exitCode === null && child.signalCode === null) {
      child.retired = true
      child.kill('SIGTERM')
    }
  }
  await new Promise((done) => setTimeout(done, 300))
  for (const profileDir of browserProfiles) {
    await rm(profileDir, { recursive: true, force: true })
  }
}

// --- report ----------------------------------------------------------------
const previous = await findPreviousRun()
const report = {
  runId,
  startedAt,
  finishedAt: new Date().toISOString(),
  timedOut,
  candidate: candidateIdentity(),
  environment: { apiUrl, webUrl: web, dataRoot: dataDir },
  options: { ...options, routes: options.routes },
  routes: routesReport,
  controls,
}
report.totals = summarize(report)
report.diff = diffRuns(previous, report)
await writeFile(resolve(evidence, 'report.json'), `${JSON.stringify(report, null, 2)}\n`)
await writeFile(resolve(evidence, 'report.md'), renderMarkdown(report))

async function findPreviousRun() {
  try {
    const entries = (await readdir(evidenceRoot)).filter((entry) => entry !== runId).sort()
    for (const entry of entries.reverse()) {
      const candidate = resolve(evidenceRoot, entry, 'report.json')
      if (!existsSync(candidate)) continue
      return JSON.parse(await readFile(candidate, 'utf8'))
    }
  } catch { /* no previous run */ }
  return null
}

const totals = report.totals
console.log('')
console.log(`routes=${totals.routes} controls=${totals.controls} clicked=${totals.clicked} skipped-guarded=${totals.skippedGuarded}`)
console.log(`categories: no-response=${totals.categories['no-response']} error-unreadable=${totals.categories['error-unreadable']} layout-suspicious=${totals.categories['layout-suspicious']} needs-provider=${totals.categories['needs-provider']}`)
console.log(`diff: new-failures=${report.diff.newFailures.length} fixed=${report.diff.fixed.length} never-clicked=${report.diff.neverClicked.length} (previous=${report.diff.previousRunId ?? 'none'})`)
console.log(`report=${resolve(evidence, 'report.md')}`)
console.log(`json=${resolve(evidence, 'report.json')}`)

if (timedOut) console.error(`FAILED: run timeout after ${options.runTimeoutSeconds}s`)
if (!options.keepScratch) {
  await rm(scratch, { recursive: true, force: true })
}
if (options.failOnNew && report.diff.newFailures.length > 0) {
  console.error(`FAILED: ${report.diff.newFailures.length} new failure(s) against ${report.diff.previousRunId}`)
  process.exitCode = 1
}
if (timedOut) process.exitCode = 1
