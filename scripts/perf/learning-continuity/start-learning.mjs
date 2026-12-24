// Drive one real LC-02 journey (#1242) on a real Chromium against an isolated
// backend and a synthetic fixture.
//
// Scenarios (--scenario):
//
//   first-create    资料页 → press 开始学习 on a unit with NO thread yet. The
//                   receipt must be a creation (201 applied), the unit must have
//                   had no thread before the press and exactly one afterwards.
//   reopen          资料页 → press 开始学习 on a unit that already has a thread.
//                   The receipt must be a reuse (200 reused) of that thread.
//   resume          /threads list → press the thread link. The note saved by an
//                   earlier session must come back in the note editor, and a
//                   warm sample restores the last workbench view too.
//   source-reading  the learner's own press on 原文对照. `--entry direct` loads
//                   the thread page; `--entry click` starts on 资料页 and presses
//                   开始学习 first.
//   note-edit       press 3. 坑点笔记, type real keyboard input into the note
//                   editor, wait for the app to save, and read the note back
//                   from the API. Only the persisted read-back counts.
//
// Temperature (--temperature):
//
//   cold  first entry in a fresh browser context
//   warm  second entry in the same context after a warmup visit (app assets and
//         the thread already loaded; for resume the last workbench view saved)
//
// The probe module collects page facts; `continuity.mjs` judges them. Evidence
// written under --out: snapshot.json, report.json, meta.json, network.json,
// readback.json. The driver only presses real controls and reads; the write the
// scenario intends is its own 开始学习 open and/or the note autosave.
import { existsSync, readdirSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import {
  SCENARIOS,
  TEMPERATURES,
  buildStartLearningReport,
  classifyOpenReceipt,
  normalizeSaveStatus,
} from './continuity.mjs'
import { describeSourceBody } from './observe.mjs'
import { probeSource } from './probe.mjs'

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    out: { type: 'string' },
    label: { type: 'string', default: 'lc02' },
    scenario: { type: 'string' },
    temperature: { type: 'string', default: 'cold' },
    entry: { type: 'string', default: '' },
    'document-id': { type: 'string' },
    'unit-id': { type: 'string' },
    'thread-id': { type: 'string' },
    'expected-revision': { type: 'string' },
    expected: { type: 'string' },
    marker: { type: 'string', default: '' },
    'timeout-ms': { type: 'string', default: '20000' },
    'press-delay-ms': { type: 'string', default: '300' },
  },
})

const origin = values.url?.replace(/\/+$/, '')
const outDir = values.out
const label = values.label
const scenario = values.scenario
const temperature = values.temperature
const timeoutMs = Number(values['timeout-ms'])
const pressDelayMs = Number(values['press-delay-ms'])
const documentId = values['document-id'] ?? null
const unitId = values['unit-id'] ?? null
const requestedThreadId = values['thread-id'] ?? null
const expectedRevision = values['expected-revision'] ?? null
const marker = values.marker ?? ''
const expected = (values.expected ?? '')
  .split('\n')
  .map((line) => line.trim())
  .filter(Boolean)

if (!origin || !outDir || !SCENARIOS.includes(scenario)) {
  console.error(
    `USAGE: start-learning.mjs --url <origin> --out <dir> --scenario <${SCENARIOS.join('|')}> ` +
      '[--temperature cold|warm] [--entry direct|click] --document-id <id> --unit-id <id> ' +
      '[--thread-id <id>] [--expected-revision <id>] [--expected <fixture text>] [--marker <text>]',
  )
  process.exit(2)
}
if (!TEMPERATURES.includes(temperature)) {
  console.error(`BLOCKED: --temperature must be one of ${TEMPERATURES.join(', ')}`)
  process.exit(2)
}
const entry =
  values.entry ||
  (scenario === 'source-reading'
    ? 'direct'
    : scenario === 'resume'
      ? 'list'
      : scenario === 'note-edit'
        ? 'direct'
        : 'click')

if (!['click', 'direct', 'list'].includes(entry)) {
  console.error(`BLOCKED: --entry must be one of click, direct, list (got ${entry})`)
  process.exit(2)
}
if (scenario === 'note-edit' && !marker) {
  console.error('BLOCKED: --scenario note-edit needs --marker (the text typed into the note)')
  process.exit(2)
}
if (scenario === 'resume' && !marker) {
  console.error('BLOCKED: --scenario resume needs --marker (the saved note marker to restore)')
  process.exit(2)
}
if (expected.length === 0 && (scenario === 'first-create' || scenario === 'reopen' || scenario === 'source-reading')) {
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
  // Reduced motion is the product setting the measurement must respect.
  args: ['--force-prefers-reduced-motion'],
})

const measuredOrigin = new URL(origin).origin
const pageErrors = []
const networkErrors = []
const httpErrors = []
const modelUnavailableHttp = []
const externalRequests = []
const recordsById = new Map()
const openUnitRequestIds = []
let capturePhase = 'warmup'
let openUnitReceipts = []
let snapshot = null
let deadlineMs = null
let journeyError = null
let flowResult = {}
let readback = {}
let browserVersion = null

async function apiGet(path) {
  try {
    const response = await fetch(`${origin}${path}`)
    const text = await response.text()
    if (!response.ok) return { ok: false, status: response.status, text }
    return { ok: true, status: response.status, json: JSON.parse(text) }
  } catch (error) {
    return { ok: false, status: null, error: String(error?.message ?? error) }
  }
}

async function readCurrentBody(page) {
  return page.evaluate(() => {
    const probe = window.__zhifanLearningContinuity
    if (!probe) return null
    for (let index = probe.frames.length - 1; index >= 0; index -= 1) {
      if (probe.frames[index].facts) {
        const current = probe.frames[index].facts.reading
        return current.panelPresent ? current : null
      }
    }
    return null
  })
}

async function waitForReadable(page) {
  const deadlineAt = Date.now() + timeoutMs
  while (Date.now() < deadlineAt) {
    const facts = await readCurrentBody(page)
    if (facts && describeSourceBody({ ...facts, expected }).readable) return true
    await page.waitForTimeout(50)
  }
  return false
}

async function waitForWorkbench(page) {
  await page.waitForSelector('h1[data-thread-revision]', { timeout: timeoutMs })
  await page.waitForSelector('[data-testid="workbench-view-body"]', { timeout: timeoutMs })
}

async function pressSourceToggle(page) {
  const toggle = page
    .locator('button', { hasText: '原文对照' })
    .filter({ hasNotText: '收起' })
    .first()
  await toggle.waitFor({ state: 'visible', timeout: timeoutMs })
  await toggle.click({ timeout: timeoutMs })
}

async function currentThreadId(page) {
  return page.evaluate(() => {
    const match = /^\/threads\/([^/]+)/.exec(window.location.pathname)
    return match ? decodeURIComponent(match[1]) : null
  })
}

async function selectedView(page) {
  return page.evaluate(() => {
    const tab = document.querySelector('[role="tab"][aria-selected="true"]')
    const id = tab ? tab.getAttribute('data-testid') : null
    return id ? id.replace(/^workbench-view-/, '') : null
  })
}

// Every thread the unit owns right now, from the public list endpoint. The list
// is the archive of record: a duplicate thread for one unit would show up here.
async function unitThreadIdsNow() {
  const listed = await apiGet('/api/study-threads?limit=200')
  const ids = (listed.json?.threads ?? [])
    .filter(
      (item) =>
        item?.sourceRef?.documentId === documentId && item?.sourceRef?.learningUnitId === unitId,
    )
    .map((item) => item.id)
  return { ok: listed.ok, status: listed.status ?? null, ids }
}

const threadUrl = () =>
  requestedThreadId ? `${origin}/threads/${encodeURIComponent(requestedThreadId)}` : null

async function warmup(page) {
  if (temperature !== 'warm') return { performed: false }
  if (scenario === 'first-create') {
    // Warm the app shell only: the target unit must still have no thread before
    // the measured press.
    await page.goto(`${origin}/`, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('[data-shell-leaf="center"]', { timeout: timeoutMs })
    await page.waitForTimeout(300)
  } else if (scenario === 'reopen' || (scenario === 'source-reading' && entry === 'click')) {
    await page.goto(`${origin}/analysis/${encodeURIComponent(documentId)}`, {
      waitUntil: 'domcontentloaded',
    })
    await page.locator('[data-testid^="start-unit-study-"]').first().waitFor({
      state: 'visible',
      timeout: timeoutMs,
    })
  } else if (scenario === 'resume') {
    // A previous visit in the same browser context: it had opened the thread and
    // last looked at 3. 坑点笔记, which is what a warm resume should restore.
    await page.goto(threadUrl(), { waitUntil: 'domcontentloaded' })
    await waitForWorkbench(page)
    const tab = page.locator('[data-testid="workbench-view-pitfall"]').first()
    await tab.waitFor({ state: 'visible', timeout: timeoutMs })
    await tab.click({ timeout: timeoutMs })
    await page.waitForSelector('#artifact-note-body', { state: 'visible', timeout: timeoutMs })
  } else {
    await page.goto(threadUrl(), { waitUntil: 'domcontentloaded' })
    await waitForWorkbench(page)
  }
  return { performed: true }
}

try {
  const context = await browser.newContext({
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
  })
  browserVersion = browser.version()
  const page = await context.newPage()
  page.on('pageerror', (error) => pageErrors.push(error.message))

  const cdp = await context.newCDPSession(page)
  await cdp.send('Network.enable')
  cdp.on('Network.requestWillBeSent', (event) => {
    let parsed
    try {
      parsed = new URL(event.request.url)
    } catch {
      return
    }
    const record = {
      requestId: event.requestId,
      phase: capturePhase,
      method: event.request.method,
      path: parsed.pathname + (parsed.search || ''),
      url: event.request.url,
      sameOrigin: parsed.origin === measuredOrigin,
      resourceType: event.type ?? null,
      requestBytes: event.request.postData
        ? Buffer.byteLength(event.request.postData, 'utf8')
        : 0,
      startedAt: event.timestamp,
      status: null,
      responseBytes: 0,
      durationMs: null,
      failed: null,
    }
    recordsById.set(event.requestId, record)
    if (capturePhase === 'measured' && parsed.origin !== measuredOrigin) {
      externalRequests.push({ method: record.method, url: record.url })
    }
    if (
      capturePhase === 'measured' &&
      record.method === 'POST' &&
      parsed.pathname === '/api/study-threads/open-unit'
    ) {
      openUnitRequestIds.push(event.requestId)
    }
  })
  cdp.on('Network.responseReceived', ({ requestId, response }) => {
    const record = recordsById.get(requestId)
    if (!record) return
    record.status = response.status
    if (record.phase !== 'measured') return
    if (!record.sameOrigin) return
    const pathname = new URL(record.url).pathname
    if (!pathname.startsWith('/api/')) return
    const status = response.status
    if (status < 400) return
    const asksForModel = new URL(record.url).searchParams.get('checkModel') === 'true'
    if (status === 503 && asksForModel) {
      modelUnavailableHttp.push({ path: pathname, status })
      return
    }
    httpErrors.push({ url: record.url, status })
  })
  cdp.on('Network.loadingFailed', ({ requestId, errorText }) => {
    const record = recordsById.get(requestId)
    if (!record) return
    record.failed = errorText
    if (record.phase !== 'measured') return
    if (record.sameOrigin && record.path.startsWith('/api/')) {
      networkErrors.push({ path: record.path, errorText })
    } else if (!record.sameOrigin) {
      networkErrors.push({ url: record.url, errorText })
    }
  })
  cdp.on('Network.loadingFinished', (event) => {
    const record = recordsById.get(event.requestId)
    if (!record) return
    record.responseBytes = event.encodedDataLength ?? 0
    record.durationMs =
      typeof event.timestamp === 'number' && typeof record.startedAt === 'number'
        ? Math.round((event.timestamp - record.startedAt) * 1000)
        : null
  })

  await page.addInitScript({ content: probeSource() })

  let warmupInfo = { performed: false }
  try {
    warmupInfo = await warmup(page)
  } catch (error) {
    journeyError = { kind: 'warmup-failed', message: String(error?.message ?? error) }
  }

  // Only the measured entry is recorded; warmup requests stay out of the
  // measured bytes and failures.
  capturePhase = 'measured'

  try {
    if (journeyError) throw new Error(journeyError.message)

    if (scenario === 'first-create' || scenario === 'reopen' || (scenario === 'source-reading' && entry === 'click')) {
      const beforeList = await unitThreadIdsNow()
      readback.unitThreadIdsBefore = beforeList
      const before = beforeList.ids
      await page.goto(`${origin}/analysis/${encodeURIComponent(documentId)}`, {
        waitUntil: 'domcontentloaded',
      })
      const startButton = page.locator('[data-testid^="start-unit-study-"]').first()
      await startButton.waitFor({ state: 'visible', timeout: timeoutMs })
      // Deliberately idle before pressing: a driver waits for actionability, a
      // learner reads what is on screen.
      if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
      await startButton.click({ timeout: timeoutMs })
      await waitForWorkbench(page)
      await pressSourceToggle(page)
      await waitForReadable(page)
      flowResult = { unitThreadIdsBefore: before }
    } else if (scenario === 'source-reading') {
      await page.goto(threadUrl(), { waitUntil: 'domcontentloaded' })
      await waitForWorkbench(page)
      if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
      await pressSourceToggle(page)
      await waitForReadable(page)
    } else if (scenario === 'resume') {
      await page.goto(`${origin}/threads`, { waitUntil: 'domcontentloaded' })
      const link = page
        .locator(`a[href="/threads/${encodeURIComponent(requestedThreadId)}"]`)
        .first()
      await link.waitFor({ state: 'visible', timeout: timeoutMs })
      if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
      await link.click({ timeout: timeoutMs })
      await waitForWorkbench(page)
      const viewOnLanding = await selectedView(page)
      if (viewOnLanding !== 'pitfall') {
        const tab = page.locator('[data-testid="workbench-view-pitfall"]').first()
        await tab.waitFor({ state: 'visible', timeout: timeoutMs })
        await tab.click({ timeout: timeoutMs })
      }
      await page.waitForSelector('#artifact-note-body', { state: 'visible', timeout: timeoutMs })
      await page.waitForFunction(
        (needle) => {
          const el = document.querySelector('#artifact-note-body')
          return Boolean(el) && typeof el.value === 'string' && el.value.includes(needle)
        },
        marker,
        { timeout: timeoutMs },
      )
      const restoredAtMs = await page.evaluate(() => performance.now())
      const observed = await page.evaluate(() => {
        const tab = document.querySelector('[role="tab"][aria-selected="true"]')
        const id = tab ? tab.getAttribute('data-testid') : null
        const match = /^\/threads\/([^/]+)/.exec(window.location.pathname)
        const editor = document.querySelector('#artifact-note-body')
        return {
          view: id ? id.replace(/^workbench-view-/, '') : null,
          threadId: match ? decodeURIComponent(match[1]) : null,
          editorBody: editor ? editor.value : null,
        }
      })
      // Then check the source body is readable too (the resumed workbench is
      // usable): 原文对照 lives in the 讲解 view.
      if (observed.view !== 'model') {
        const modelTab = page.locator('[data-testid="workbench-view-model"]').first()
        await modelTab.waitFor({ state: 'visible', timeout: timeoutMs })
        await modelTab.click({ timeout: timeoutMs })
      }
      await pressSourceToggle(page)
      await waitForReadable(page)
      flowResult = {
        targetSatisfiedAtMs: restoredAtMs,
        resumeObserved: { ...observed, view: viewOnLanding },
        resumeExpectedView: temperature === 'warm' ? 'pitfall' : null,
      }
    } else if (scenario === 'note-edit') {
      await page.goto(threadUrl(), { waitUntil: 'domcontentloaded' })
      await waitForWorkbench(page)
      const tab = page.locator('[data-testid="workbench-view-pitfall"]').first()
      await tab.waitFor({ state: 'visible', timeout: timeoutMs })
      if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
      await tab.click({ timeout: timeoutMs })
      await page.waitForSelector('#artifact-note-body', { state: 'visible', timeout: timeoutMs })
      const resolvedThreadId = requestedThreadId ?? (await currentThreadId(page))
      const threadRead = await apiGet(`/api/study-threads/${encodeURIComponent(resolvedThreadId)}`)
      const noteId = threadRead.json?.thread?.noteId ?? null
      if (!noteId) throw new Error('note-edit: the thread has no bound note to edit')
      const noteBefore = await apiGet(`/api/notes/${encodeURIComponent(noteId)}`)
      const revisionBefore = noteBefore.json?.revision ?? null
      const bodyBefore = noteBefore.json?.bodyMarkdown ?? ''
      const textarea = page.locator('#artifact-note-body').first()
      await textarea.click({ timeout: timeoutMs })
      await page.keyboard.type(marker, { delay: 15 })
      const editorAfter = await textarea.inputValue()
      let saved = null
      let lastStatusText = null
      const deadlineAt = Date.now() + timeoutMs
      while (Date.now() < deadlineAt) {
        lastStatusText = await page
          .locator('[data-testid="draft-save-status"]')
          .first()
          .textContent({ timeout: 1000 })
          .catch(() => null)
        if (normalizeSaveStatus(lastStatusText) === 'saved') {
          const noteNow = await apiGet(`/api/notes/${encodeURIComponent(noteId)}`)
          if (
            noteNow.ok &&
            typeof noteNow.json?.bodyMarkdown === 'string' &&
            noteNow.json.bodyMarkdown.includes(marker) &&
            Number.isFinite(revisionBefore) &&
            Number.isFinite(noteNow.json?.revision) &&
            noteNow.json.revision > revisionBefore
          ) {
            saved = {
              atMs: await page.evaluate(() => performance.now()),
              statusText: lastStatusText,
              note: noteNow.json,
            }
            break
          }
        }
        await page.waitForTimeout(100)
      }
      readback.noteBefore = { revision: revisionBefore, bodyMarkdown: bodyBefore }
      readback.noteAfter = saved
        ? { revision: saved.note.revision, bodyMarkdown: saved.note.bodyMarkdown }
        : null
      flowResult = {
        noteId,
        targetSatisfiedAtMs: saved?.atMs ?? null,
        noteEdit: {
          typedText: marker,
          editorBefore: bodyBefore,
          editorAfter,
          savedBody: saved?.note?.bodyMarkdown ?? null,
          revisionBefore,
          revisionAfter: saved?.note?.revision ?? null,
          saveStatusText: saved?.statusText ?? lastStatusText,
        },
      }
    }
  } catch (error) {
    journeyError = journeyError ?? { kind: 'driver-error', message: String(error?.message ?? error) }
  }

  deadlineMs = await page.evaluate(() => performance.now()).catch(() => null)
  snapshot = await page
    .evaluate(() => {
      if (window.__zhifanLearningContinuityStop) window.__zhifanLearningContinuityStop()
      return window.__zhifanLearningContinuitySnapshot
        ? window.__zhifanLearningContinuitySnapshot()
        : null
    })
    .catch(() => null)

  // Read the actual receipt bodies of the open-unit calls this run sent.
  for (const requestId of openUnitRequestIds) {
    try {
      const { body } = await cdp.send('Network.getResponseBody', { requestId })
      openUnitReceipts.push({
        requestId,
        httpStatus: recordsById.get(requestId)?.status ?? null,
        body: JSON.parse(body),
      })
    } catch (error) {
      openUnitReceipts.push({
        requestId,
        httpStatus: recordsById.get(requestId)?.status ?? null,
        body: null,
        error: String(error?.message ?? error),
      })
    }
  }

  // Read-backs from the API, on the same origin the page used.
  const landedThreadId =
    (await currentThreadId(page).catch(() => null)) ??
    requestedThreadId ??
    openUnitReceipts[0]?.body?.bundle?.thread?.id ??
    null
  const threadRead = landedThreadId
    ? await apiGet(`/api/study-threads/${encodeURIComponent(landedThreadId)}`)
    : { ok: false, status: null }
  readback.thread = { threadId: landedThreadId, ok: threadRead.ok, status: threadRead.status ?? null, json: threadRead.json ?? null }
  if (scenario === 'note-edit' || scenario === 'resume') {
    const noteId = flowResult.noteId ?? threadRead.json?.thread?.noteId ?? null
    if (noteId) {
      const noteRead = await apiGet(`/api/notes/${encodeURIComponent(noteId)}`)
      readback.note = { noteId, ok: noteRead.ok, status: noteRead.status ?? null, json: noteRead.json ?? null }
    }
  }
  if (documentId && unitId) {
    readback.unitThreadIdsAfterList = await unitThreadIdsNow()
    readback.unitThreadIdsAfter = readback.unitThreadIdsAfterList.ids
  }
} catch (error) {
  journeyError = journeyError ?? { kind: 'driver-error', message: String(error?.message ?? error) }
} finally {
  await browser.close()
}

const measuredRequests = [...recordsById.values()].filter((record) => record.phase === 'measured')
const apiRequests = measuredRequests
  .filter((record) => record.sameOrigin && record.path.startsWith('/api/'))
  .map((record) => ({ method: record.method, path: record.path, status: record.status }))
const writes = apiRequests.filter((record) => record.method !== 'GET' && record.method !== 'HEAD')
const requestTotals = measuredRequests.reduce(
  (totals, record) => ({
    requests: totals.requests + 1,
    requestBytes: totals.requestBytes + (record.requestBytes ?? 0),
    responseBytes: totals.responseBytes + (record.responseBytes ?? 0),
  }),
  { requests: 0, requestBytes: 0, responseBytes: 0 },
)

const primaryReceipt = openUnitReceipts[0] ?? null
const receipt = primaryReceipt
  ? classifyOpenReceipt({ httpStatus: primaryReceipt.httpStatus, body: primaryReceipt.body })
  : null

const report = buildStartLearningReport({
  scenario,
  temperature,
  entry: entry === 'list' ? 'list' : entry,
  snapshot: snapshot ?? { installedAt: 0, frames: [], activations: [] },
  expected,
  deadlineMs,
  pageErrors,
  networkErrors,
  httpErrors,
  receipt,
  readBack: readback.thread?.json ?? null,
  unitThreadIds: readback.unitThreadIdsAfter ?? null,
  unitThreadIdsBefore: flowResult.unitThreadIdsBefore ?? null,
  expectedSource:
    documentId && unitId
      ? {
          documentId,
          learningUnitId: unitId,
          ...(expectedRevision ? { contentRevisionId: expectedRevision } : {}),
        }
      : null,
  expectedThreadId: requestedThreadId,
  noteEdit: flowResult.noteEdit ?? null,
  noteInputAtMs:
    flowResult.noteEdit && snapshot
      ? (snapshot.activations ?? [])
          .filter(
            (event) =>
              event.isTrusted === true && event.type === 'keydown' && event.onNoteBody === true,
          )
          .map((event) => event.atMs)[0] ?? null
      : null,
  noteSavedAtMs: flowResult.noteEdit?.savedBody ? (flowResult.targetSatisfiedAtMs ?? null) : null,
  resumeObserved: flowResult.resumeObserved ?? null,
  resumeMarker: marker,
  resumeExpectedView: flowResult.resumeExpectedView ?? null,
  writes,
  noteId:
    scenario === 'note-edit'
      ? (flowResult.noteId ?? readback.thread?.json?.thread?.noteId ?? null)
      : null,
  targetSatisfiedAtMs: flowResult.targetSatisfiedAtMs ?? null,
  externalRequests,
})
report.diagnostics.modelUnavailableHttp = modelUnavailableHttp
report.diagnostics.apiRequests = apiRequests
report.diagnostics.apiWrites = writes
report.diagnostics.requestTotals = {
  ...requestTotals,
  bytes: requestTotals.requestBytes + requestTotals.responseBytes,
}
report.diagnostics.unexpectedApiWrites = report.writes.unexpected
if (journeyError) {
  report.diagnostics.journeyError = journeyError
  report.verificationProblems = [...new Set([...report.verificationProblems, journeyError.kind])]
  report.outcome = {
    kind: 'FAILED',
    reason: journeyError.kind,
    atMs: null,
    message: journeyError.message,
  }
}

await mkdir(outDir, { recursive: true })
const network = {
  label,
  scenario,
  temperature,
  entry,
  requests: measuredRequests.map((record) => ({
    method: record.method,
    path: record.path,
    url: record.url,
    sameOrigin: record.sameOrigin,
    resourceType: record.resourceType,
    status: record.status,
    failed: record.failed,
    requestBytes: record.requestBytes ?? 0,
    responseBytes: record.responseBytes ?? 0,
    durationMs: record.durationMs,
  })),
  externalRequests,
  networkErrors,
  httpErrors,
  modelUnavailableHttp,
  totals: {
    ...requestTotals,
    bytes: requestTotals.requestBytes + requestTotals.responseBytes,
  },
}
const meta = {
  label,
  scenario,
  temperature,
  entry,
  head: process.env.HEAD_SHA ?? null,
  head_tree: process.env.HEAD_TREE ?? null,
  chromium: browserVersion,
  executablePath: executablePath ?? 'playwright-default',
  node: process.version,
  origin,
  documentId,
  unitId,
  requestedThreadId,
  expectedRevision,
  marker: marker || null,
  viewport: { width: 1440, height: 900 },
  reducedMotion: true,
  timeoutMs,
  pressDelayMs,
  warmup: warmupInfo,
  expected,
  receipt: primaryReceipt ? { httpStatus: primaryReceipt.httpStatus, status: primaryReceipt.body?.status ?? null } : null,
}

await writeFile(join(outDir, 'snapshot.json'), JSON.stringify(snapshot ?? {}, null, 2) + '\n')
await writeFile(join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n')
await writeFile(join(outDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n')
await writeFile(join(outDir, 'network.json'), JSON.stringify(network, null, 2) + '\n')
await writeFile(join(outDir, 'readback.json'), JSON.stringify(readback, null, 2) + '\n')

console.log(
  JSON.stringify({
    label,
    scenario,
    temperature,
    entry,
    outcome: report.outcome,
    activationToSatisfiedMs: report.activationToSatisfiedMs,
    beforeChoiceMs: report.choiceTiming?.beforeChoiceMs ?? null,
    afterChoiceMs: report.choiceTiming?.afterChoiceMs ?? null,
    receipt: report.receipt?.kind ?? null,
    identityOk: report.identity?.ok ?? null,
    noteEditable: report.note?.editable ?? null,
    resumeRestored: report.resume?.restored ?? null,
    verificationProblems: report.verificationProblems,
    bytes: network.totals.bytes,
    requests: network.totals.requests,
    unexpectedApiWrites: report.writes?.unexpected?.length ?? 0,
  }),
)

// The report carries every failure as a measured outcome; only a broken driver
// (no snapshot at all) is an exit code, so a series keeps its failed samples.
if (!snapshot) process.exit(1)
process.exit(0)
