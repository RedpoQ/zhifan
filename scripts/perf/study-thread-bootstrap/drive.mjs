// Drive one browser entry into a study thread and record what it cost (#1226).
//
// The measurement is the first entry into a thread before any view switch: one
// page load, the default workbench view, no user interaction. Everything comes
// from the running page itself:
//
//   requests  every /api/ request the page sent, by method and path, counted
//   bytes     CDP Network.loadingFinished encodedDataLength per request (the
//             encoded response body Chromium actually received), plus the
//             request postData length; headers are not included
//   visible   performance.now() when the thread header first exists in the DOM
//   quiet     the moment no /api/ activity has happened for --quiet-ms
//
// Nothing here writes to the app: the driver only navigates and reads.
import { existsSync, readdirSync } from 'node:fs'
import { writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

// The browser lives in the worktree's frontend devDependencies. Resolve it by
// explicit path when the caller names one, so this script works from any cwd.
const playwrightEntry = process.env.ZHIFAN_PLAYWRIGHT_ENTRY
const playwrightModule = playwrightEntry
  ? await import(pathToFileURL(playwrightEntry).href)
  : await import('playwright')
// The published entry is CommonJS, so the namespace object carries the real
// exports under `default`; accept either shape instead of guessing per version.
const chromium = playwrightModule.chromium ?? playwrightModule.default?.chromium
if (!chromium) throw new Error(`playwright entry has no chromium: ${playwrightEntry ?? 'playwright'}`)

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    'thread-id': { type: 'string' },
    label: { type: 'string' },
    out: { type: 'string' },
    'quiet-ms': { type: 'string', default: '800' },
    'timeout-ms': { type: 'string', default: '30000' },
    flow: { type: 'string', default: 'direct' },
    'document-id': { type: 'string' },
  },
})

const target = values.url
const threadId = values['thread-id']
const label = values.label ?? 'run'
const quietMs = Number(values['quiet-ms'])
const timeoutMs = Number(values['timeout-ms'])
const flow = values.flow
const documentId = values['document-id']

if (flow !== 'direct' && flow !== 'click') {
  console.error(`UNKNOWN flow: ${flow} (expected direct or click)`)
  process.exit(2)
}
if (!target || (!threadId && flow === 'direct') || (flow === 'click' && !documentId)) {
  console.error(
    'USAGE: drive.mjs --url <origin> --out <file> [--flow direct --thread-id <id>] ' +
      '[--flow click --document-id <id>] [--label name]',
  )
  process.exit(2)
}

// `direct` loads the thread page the way a bookmark does. `click` starts one
// screen earlier, on the unit the learner is looking at, and presses the button
// the product actually shows - so the number covers "I pressed 开始学习" to "the
// workbench is usable", not "this URL painted" (#1226).
const origin = target.replace(/\/+$/, '')
const entryUrl =
  flow === 'click'
    ? `${origin}/analysis/${encodeURIComponent(documentId)}`
    : `${origin}/threads/${encodeURIComponent(threadId)}`

function isApiPath(pathname) {
  return pathname.startsWith('/api/') || pathname === '/health'
}

// A machine can have a Playwright browser cache built by a different Playwright
// version than the one in this worktree. Rather than fail or silently download,
// fall back to any installed Chromium and record the executable that ran.
function cachedChromium() {
  const root = process.env.PLAYWRIGHT_BROWSERS_PATH || join(homedir(), '.cache', 'ms-playwright')
  let entries
  try {
    entries = readdirSync(root)
  } catch {
    return null
  }
  for (const name of entries.filter((item) => /^chromium-\d+$/.test(item)).sort().reverse()) {
    const candidate = join(root, name, 'chrome-linux64', 'chrome')
    if (existsSync(candidate)) return candidate
  }
  return null
}

const executablePath = process.env.ZHIFAN_CHROMIUM_EXECUTABLE || cachedChromium() || undefined
const launch = async () => {
  try {
    return await chromium.launch({ executablePath })
  } catch (error) {
    if (executablePath || !String(error).includes("Executable doesn't exist")) throw error
    const fallback = cachedChromium()
    if (!fallback) throw error
    return chromium.launch({ executablePath: fallback })
  }
}

const browser = await launch()
const result = {
  label,
  head_tree: process.env.HEAD_TREE,
  entryUrl,
  chromium: browser.version(),
  executablePath: executablePath ?? 'playwright-default',
  requests: [],
  totals: {},
  visibleMs: null,
  quietMs: null,
  pageErrors: [],
}
try {
  const context = await browser.newContext({ locale: 'zh-CN', viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  page.on('pageerror', (error) => result.pageErrors.push(error.message))

  await page.addInitScript(() => {
    const marks = { shell: null, header: null, viewBody: null }
    window.__zhifanBench = marks
    const check = () => {
      if (marks.shell === null && document.querySelector('[data-shell-leaf="center"]')) {
        marks.shell = performance.now()
      }
      if (marks.header === null && document.querySelector('h1[data-thread-revision]')) {
        marks.header = performance.now()
      }
      if (marks.viewBody === null && document.querySelector('[data-testid="workbench-view-body"]')) {
        marks.viewBody = performance.now()
      }
    }
    const observer = new MutationObserver(check)
    // At document_start `documentElement` can still be null; observing the
    // document itself covers both cases and never throws in the page.
    observer.observe(document.documentElement ?? document, { childList: true, subtree: true })
    queueMicrotask(check)
  })

  const cdp = await context.newCDPSession(page)
  const pending = new Map()
  const errorResponses = new Map()
  let lastApiActivity = 0
  let apiStarted = 0
  let navigationStart
  result.networkErrors = []
  await cdp.send('Network.enable')
  cdp.on('Network.requestWillBeSent', (event) => {
    let url
    try {
      url = new URL(event.request.url)
    } catch {
      return
    }
    if (event.type === 'Document') navigationStart = event.timestamp
    if (!isApiPath(url.pathname)) return
    const requestBytes = event.request.postData ? Buffer.byteLength(event.request.postData, 'utf8') : 0
    const stack = Array.isArray(event.initiator?.stack?.callFrames)
      ? event.initiator.stack.callFrames[0]
      : null
    pending.set(event.requestId, {
      method: event.request.method,
      path: url.pathname + (url.search || ''),
      requestBytes,
      startedAt: event.timestamp,
      priority: event.request.initialPriority,
      initiator: stack
        ? `${stack.functionName || '(anonymous)'}@${stack.url}:${stack.lineNumber + 1}`
        : (event.initiator?.type ?? ''),
    })
    apiStarted += 1
    lastApiActivity = Date.now()
  })
  cdp.on('Network.responseReceived', ({ requestId, response }) => {
    const record = pending.get(requestId)
    if (!record) return
    record.status = response.status
    if (response.status >= 400) errorResponses.set(requestId, record.path)
  })
  cdp.on('Network.loadingFailed', ({ requestId, errorText }) => {
    const record = pending.get(requestId)
    if (!record) return
    pending.delete(requestId)
    result.networkErrors.push({ path: record.path, errorText })
    lastApiActivity = Date.now()
  })
  cdp.on('Network.loadingFinished', (event) => {
    const record = pending.get(event.requestId)
    if (!record) return
    pending.delete(event.requestId)
    result.requests.push({
      method: record.method,
      path: record.path,
      status: record.status,
      priority: record.priority,
      startMs: Math.round((record.startedAt - navigationStart) * 1000),
      endMs: Math.round((event.timestamp - navigationStart) * 1000),
      requestBytes: record.requestBytes,
      durationMs:
        typeof event.timestamp === 'number' && typeof record.startedAt === 'number'
          ? Math.round((event.timestamp - record.startedAt) * 1000)
          : null,
      initiator: record.initiator,
      responseBytes: event.encodedDataLength ?? 0,
      responseBodyBytes: event.encodedDataLength ?? 0,
    })
    lastApiActivity = Date.now()
  })

  await page.goto(entryUrl, { waitUntil: 'domcontentloaded' })
  if (flow === 'click') {
    // The real first entry: the learner presses the button on the unit page.
    // The click mark is when the press landed, so the reported cost is what the
    // press set in motion - not the page load that preceded it.
    const button = page.locator('[data-testid^="start-unit-study-"]').first()
    await button.waitFor({ state: 'visible', timeout: timeoutMs })
    result.clickedAtMs = await page.evaluate(() => performance.now())
    await button.click()
  }
  await page.waitForSelector('h1[data-thread-revision]', { timeout: timeoutMs })
  await page.waitForSelector('[data-testid="workbench-view-body"]', { timeout: timeoutMs })

  const deadline = Date.now() + timeoutMs
  let quietAt = null
  while (Date.now() < deadline) {
    await page.waitForTimeout(50)
    if (apiStarted === 0 || Date.now() - lastApiActivity >= quietMs) {
      quietAt = Date.now()
      break
    }
  }

  const marks = await page.evaluate(() => window.__zhifanBench)
  result.apiStarted = apiStarted
  result.pending = [...pending.values()].map(({ path }) => path)
  result.httpErrors = result.requests.filter(({ status }) => !(status >= 200 && status < 400))
  result.errorResponses = []
  for (const [requestId, path] of errorResponses) {
    const { body } = await cdp.send('Network.getResponseBody', { requestId })
    const response = JSON.parse(body)
    const detail = response.detail ?? response
    result.errorResponses.push({ path, code: detail.code, reason: detail.reason })
  }
  result.modelReasons = await page.locator('[data-model-reason]').evaluateAll(
    (nodes) => nodes.map((node) => node.getAttribute('data-model-reason')),
  )
  result.marks = marks
  result.visibleMs = marks.header
  // From the press to the thread title first existing in the DOM. Null for the
  // direct flow, which has no press to measure from. This is a title-DOM proxy
  // kept for #1226 comparability, not time-to-usable-body (#1241 measures that
  // separately in scripts/perf/learning-continuity).
  result.clickToUsableMs =
    flow === 'click' && typeof result.clickedAtMs === 'number' && typeof marks.header === 'number'
      ? Math.round(marks.header - result.clickedAtMs)
      : null
  result.clickToViewBodyMs = flow === 'click' ? Math.round(marks.viewBody - result.clickedAtMs) : null
  result.shellMs = marks.shell
  result.viewBodyMs = marks.viewBody
  result.quietAtMs = quietAt === null ? null : await page.evaluate(() => performance.now())
  result.quieted = quietAt !== null
  result.dataThreadRevision = await page.getAttribute('h1[data-thread-revision]', 'data-thread-revision')
  result.title = (await page.textContent('h1[data-thread-revision]'))?.trim() ?? null
  result.threadId = threadId ?? (await page.evaluate(() => window.location.pathname.match(/\/threads\/([^/?#]+)/)?.[1] ?? null))
} finally {
  await browser.close()
}

const byPath = new Map()
for (const request of result.requests) {
  const key = `${request.method} ${request.path}`
  const entry = byPath.get(key) ?? { key, count: 0, requestBytes: 0, responseBytes: 0 }
  entry.count += 1
  entry.requestBytes += request.requestBytes
  entry.responseBytes += request.responseBytes
  byPath.set(key, entry)
}
result.requestsByPath = [...byPath.values()].sort((a, b) => a.key.localeCompare(b.key))
result.totals = {
  requests: result.requests.length,
  requestBytes: result.requests.reduce((sum, item) => sum + item.requestBytes, 0),
  responseBytes: result.requests.reduce((sum, item) => sum + item.responseBytes, 0),
}
result.totals.bytes = result.totals.requestBytes + result.totals.responseBytes
result.totals.reads = result.requests.filter((item) => item.method === 'GET').length

if (values.out) {
  await writeFile(values.out, JSON.stringify(result, null, 2) + '\n', 'utf8')
}
console.log(
  JSON.stringify({
    label,
    ...result.totals,
    visibleMs: result.visibleMs,
    clickToUsableMs: result.clickToUsableMs,
    paths: result.requestsByPath.length,
  }),
)
if (!result.quieted || result.pageErrors.length || result.networkErrors.length || result.pending.length || result.apiStarted !== result.requests.length) {
  console.error(`BLOCKED: ${label} did not settle cleanly (quieted=${result.quieted} pageErrors=${result.pageErrors.length})`)
  process.exit(1)
}
