// Drive the real learning journey and record what the learner waited for (#1241).
//
// One journey per run, on a real Chromium against an isolated backend:
//
//   open the 资料 page for the fixture document
//   press 开始学习                     <- activation #1, timed on the page clock
//   land on the workbench, press 原文对照  <- activation #2, the source body
//   wait until the fixture body text is readable in that panel, or the deadline
//   close 原文对照 and open it again     <- proves a later re-block is counted
//
// The probe module collects facts per animation frame; `replay.mjs` judges them.
// Nothing in the page writes: the driver only presses controls a learner
// presses, and reads the page's own DOM. The one write the app performs is the
// 开始学习 press opening the unit's study thread; any other write or any request
// off the measured origin is recorded and fails the run.
//
// Evidence written under --out:
//   snapshot.json   every probe frame and activation, unfiltered
//   report.json     the judged account for this run
//   meta.json       head/tree, versions, fixture, ports and the command
import { existsSync, readdirSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import { describeSourceBody } from './observe.mjs'
import { probeSource } from './probe.mjs'
import { buildJourneyReport } from './replay.mjs'

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    'document-id': { type: 'string' },
    expected: { type: 'string' },
    out: { type: 'string' },
    label: { type: 'string', default: 'journey' },
    'timeout-ms': { type: 'string', default: '20000' },
    'press-delay-ms': { type: 'string', default: '300' },
    reblock: { type: 'boolean', default: true },
  },
})

const origin = values.url?.replace(/\/+$/, '')
const documentId = values['document-id']
const outDir = values.out
const label = values.label
const timeoutMs = Number(values['timeout-ms'])
const pressDelayMs = Number(values['press-delay-ms'])
const reblock = values.reblock !== false
// The known body text of the uploaded fixture, one paragraph per line.
const expected = (values.expected ?? '')
  .split('\n')
  .map((line) => line.trim())
  .filter(Boolean)

if (!origin || !documentId || !outDir) {
  console.error(
    'USAGE: journey.mjs --url <origin> --document-id <id> --expected <fixture text> --out <dir>',
  )
  process.exit(2)
}
if (expected.length === 0) {
  console.error('BLOCKED: --expected needs at least one line of fixture body text')
  process.exit(2)
}

const playwrightEntry = process.env.ZHIFAN_PLAYWRIGHT_ENTRY
const playwrightModule = playwrightEntry
  ? await import(pathToFileURL(playwrightEntry).href)
  : await import('playwright')
const chromium = playwrightModule.chromium ?? playwrightModule.default?.chromium
if (!chromium) throw new Error(`playwright entry has no chromium: ${playwrightEntry ?? 'playwright'}`)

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
const browser = await chromium.launch({
  executablePath,
  // Reduced motion is a product setting the measurement must respect: a page
  // that only settles because an animation was disabled would not be the
  // shipped experience.
  args: ['--force-prefers-reduced-motion'],
})

const pageErrors = []
const networkErrors = []
const httpErrors = []
const modelUnavailableHttp = []
let snapshot = null
let deadlineMs = null
let journeyError = null
const apiRequests = []
const externalRequests = []

try {
  const context = await browser.newContext({
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
  })
  const page = await context.newPage()
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.origin !== new URL(origin).origin) {
      externalRequests.push({ method: request.method(), url: request.url() })
      return
    }
    if (!url.pathname.startsWith('/api/') && url.pathname !== '/health') return
    apiRequests.push({ method: request.method(), path: url.pathname + url.search })
  })
  page.on('pageerror', (error) => pageErrors.push(error.message))
  page.on('requestfailed', (request) => {
    if (!request.url().includes('/api/')) return
    networkErrors.push({ url: request.url(), error: request.failure()?.errorText ?? 'failed' })
  })
  page.on('response', (response) => {
    if (!response.url().includes('/api/')) return
    const status = response.status()
    if (status < 400) return
    // The no-model path answers 503 MODEL_NOT_CONFIGURED on endpoints that ask
    // whether a model is usable. That is this run's expected condition, kept
    // apart from a broken request; the page-side reason is still recorded.
    const url = new URL(response.url())
    const asksForModel = url.searchParams.get('checkModel') === 'true'
    if (status === 503 && asksForModel) {
      modelUnavailableHttp.push({ path: url.pathname, status })
      return
    }
    httpErrors.push({ url: response.url(), status })
  })

  await page.addInitScript({ content: probeSource() })

  // --- The 资料 page: the unit the learner is looking at ---------------
  await page.goto(`${origin}/analysis/${encodeURIComponent(documentId)}`, {
    waitUntil: 'domcontentloaded',
  })
  const startButton = page.locator('[data-testid^="start-unit-study-"]').first()
  await startButton.waitFor({ state: 'visible', timeout: timeoutMs })

  // Deliberately idle before pressing: a driver waits for actionability, a
  // learner reads what is on screen. That wait is the harness's, not the
  // learner's, so the probe records the press as the activation and the
  // report keeps this delay apart from the wait being measured.
  if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)

  // A real press: the driver moves the mouse and clicks, so the page sees a
  // trusted activation instead of a synthetic one.
  await startButton.click({ timeout: timeoutMs })

  // --- The workbench: open 原文对照 and wait for the fixture body ------
  await page.waitForSelector('h1[data-thread-revision]', { timeout: timeoutMs })
  await page.waitForSelector('[data-testid="workbench-view-body"]', { timeout: timeoutMs })

  const sourceToggle = page
    .locator('button', { hasText: '原文对照' })
    .filter({ hasNotText: '收起' })
    .first()
  let togglePressed = true
  try {
    await sourceToggle.waitFor({ state: 'visible', timeout: timeoutMs })
    await sourceToggle.click({ timeout: timeoutMs })
  } catch (error) {
    togglePressed = false
    journeyError = { kind: 'source-toggle-unavailable', message: String(error?.message ?? error) }
  }

  // The judge runs here, not in the page: the driver asks for the current facts
  // and applies the same pure functions the deterministic tests pin.
  const readCurrentBody = () =>
    page.evaluate(() => {
      const probe = window.__zhifanLearningContinuity
      for (let index = probe.frames.length - 1; index >= 0; index -= 1) {
        if (probe.frames[index].facts) {
          const current = probe.frames[index].facts.reading
          return current.panelPresent ? current : null
        }
      }
      return null
    })

  const deadlineAt = Date.now() + timeoutMs
  let readable = false
  while (Date.now() < deadlineAt) {
    const facts = await readCurrentBody()
    if (facts && describeSourceBody({ ...facts, expected }).readable) {
      readable = true
      break
    }
    await page.waitForTimeout(50)
  }

  // Re-block on purpose: close the source panel and open it again. The body
  // stops being readable and has to come back, so the real run produces a
  // second blocked span and proves the account joins spans instead of hiding
  // the second wait.
  if (readable && reblock) {
    try {
      const closeToggle = page.locator('button', { hasText: '收起原文对照' }).first()
      await closeToggle.waitFor({ state: 'visible', timeout: timeoutMs })
      await closeToggle.click({ timeout: timeoutMs })
      await page.waitForFunction(
        () => !document.querySelector('[data-testid="explainer-source-compare"]'),
        null,
        { timeout: timeoutMs },
      )
      const reopen = page
        .locator('button', { hasText: '原文对照' })
        .filter({ hasNotText: '收起' })
        .first()
      await reopen.waitFor({ state: 'visible', timeout: timeoutMs })
      await reopen.click({ timeout: timeoutMs })
      const reblockDeadline = Date.now() + timeoutMs
      while (Date.now() < reblockDeadline) {
        const again = await readCurrentBody()
        if (again && describeSourceBody({ ...again, expected }).readable) break
        await page.waitForTimeout(50)
      }
    } catch (error) {
      journeyError = journeyError ?? {
        kind: 'reblock-step-failed',
        message: String(error?.message ?? error),
      }
    }
  }

  deadlineMs = await page.evaluate(() => performance.now())
  snapshot = await page.evaluate(() => {
    window.__zhifanLearningContinuityStop()
    return window.__zhifanLearningContinuitySnapshot()
  })
  snapshot.meta = {
    entryUrl: page.url(),
    togglePressed,
    apiRequests,
  }
} catch (error) {
  journeyError = journeyError ?? { kind: 'driver-error', message: String(error?.message ?? error) }
} finally {
  await browser.close()
}

const report = buildJourneyReport({
  snapshot: snapshot ?? { installedAt: 0, frames: [], activations: [] },
  expected,
  pressKind: 'startStudy',
  deadlineMs,
  pageErrors,
  networkErrors,
  httpErrors,
})
report.diagnostics.modelUnavailableHttp = modelUnavailableHttp
if (snapshot?.meta?.apiRequests) {
  report.diagnostics.apiRequests = snapshot.meta.apiRequests
  report.diagnostics.apiWrites = snapshot.meta.apiRequests.filter((item) => item.method !== 'GET')
  report.diagnostics.externalRequests = externalRequests
  // The one write this journey intends is opening the unit's study thread.
  // Anything else the app writes, and any request off the measured origin, is
  // news: it is recorded and fails the run instead of being summed into a time.
  report.diagnostics.expectedActionWrites = report.diagnostics.apiWrites.filter(
    (item) => item.method === 'POST' && item.path === '/api/study-threads/open-unit',
  )
  report.diagnostics.unexpectedApiWrites = report.diagnostics.apiWrites.filter(
    (item) => !(item.method === 'POST' && item.path === '/api/study-threads/open-unit'),
  )
}
if (report.diagnostics.unexpectedApiWrites?.length > 0) {
  journeyError = journeyError ?? {
    kind: 'unexpected-app-write',
    message: JSON.stringify(report.diagnostics.unexpectedApiWrites),
  }
} else if (report.diagnostics.externalRequests?.length > 0) {
  journeyError = journeyError ?? {
    kind: 'external-request',
    message: JSON.stringify(report.diagnostics.externalRequests),
  }
}
if (journeyError) {
  report.diagnostics.journeyError = journeyError
  report.outcome = {
    kind: 'FAILED',
    reason: journeyError.kind,
    atMs: null,
    message: journeyError.message,
  }
}

await mkdir(outDir, { recursive: true })
const meta = {
  label,
  head: process.env.HEAD_SHA ?? null,
  head_tree: process.env.HEAD_TREE ?? null,
  chromium: browser.version(),
  executablePath: executablePath ?? 'playwright-default',
  node: process.version,
  origin,
  documentId,
  viewport: { width: 1440, height: 900 },
  reducedMotion: true,
  expected,
  timeoutMs,
  pressDelayMs,
  reblock,
  url: snapshot?.meta?.entryUrl ?? null,
}
await writeFile(join(outDir, 'snapshot.json'), JSON.stringify(snapshot ?? {}, null, 2) + '\n')
await writeFile(join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n')
await writeFile(join(outDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n')

console.log(
  JSON.stringify({
    label,
    outcome: report.outcome,
    activationToSatisfiedMs: report.activationToSatisfiedMs,
    marks: report.marks,
    taskBlockedMs: report.account?.task.totalMs ?? null,
    workbenchBlockedMs: report.account?.workbench.totalMs ?? null,
    unknownMs: report.account?.workbench.unknownMs ?? null,
    undecided: report.capabilities.undecided,
    samples: report.sampleCount,
    reblockCount: report.reblockCount,
    apiWrites: report.diagnostics.apiWrites?.length ?? 0,
    unexpectedApiWrites: report.diagnostics.unexpectedApiWrites?.length ?? 0,
    externalRequests: report.diagnostics.externalRequests?.length ?? 0,
    modelUnavailableHttp: modelUnavailableHttp.length,
    pageErrors: pageErrors.length,
    networkErrors: networkErrors.length,
    httpErrors: httpErrors.length,
  }),
)

// A run that did not satisfy the target is a measurement result, not a script
// failure: the report says which kind. Only a broken driver, a page error or an
// unexpected app write is an exit code, so the series can still be summarised
// from the evidence.
if (!snapshot) process.exit(1)
if (pageErrors.length > 0) process.exit(1)
process.exit(0)
