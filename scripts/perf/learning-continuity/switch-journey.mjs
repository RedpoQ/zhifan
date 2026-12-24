// Drive the workbench state-switching journey and record what survives (#1245).
//
// One run is a real learner's round trip on a real Chromium against an isolated
// backend with no provider configured:
//
//   thread A: open 原文对照, scroll to a paragraph, write and save 坑点笔记,
//             look at 巩固测验
//   leave A from the 坑点笔记 view, visit thread B, write B's own draft
//   return to A: did the view, the draft, the selection, the source paragraph,
//                the practice surface and the focus come back?
//   cycle 0 also: an external note revision change while away, and one held
//                background read (`entry-extras`) released after the learner
//                already went back to typing
//
// Nothing here writes to the product except what a learner's own typing does
// through the existing draft owners (PUT /api/notes/{id}). Two things are shaped
// by the driver and labelled as such in the report:
//
//   controlled-late-read       `GET .../entry-extras` is held by a Playwright
//                              route gate and released on purpose, so the late
//                              arrival is deterministic
//   controlled-content-revision the note body is changed through the public API
//                              while the learner is on the other thread
//
// No provider is configured and no model-calling control is pressed; the run
// audits every request and fails on a model call or an unexpected write.
//
// Evidence written under --out:
//   snapshot.json   every probe frame, activation and marker, unfiltered
//   report.json     the judged per-cycle return reports and the request audit
//   meta.json       head/tree, versions, fixture ids and the command
import { existsSync, readdirSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import {
  auditRequests,
  buildEventTimeline,
  classifyWindowChange,
  describeDimensionRestore,
  describeReturn,
  extractState,
  firstRestoredMs,
  framesToStateSamples,
  judgeBackgroundArrival,
  measureLayoutShift,
} from './restore.mjs'
import { stateProbeSource } from './state-probe.mjs'

const NOTE_A_TEXT = '循环边界要写清：左闭右开与左闭右闭不能混用。'
const NOTE_B_TEXT = '每轮比较后区间减半，比较次数随数据量对数增长。'
const NOTE_A_LATE_SUFFIX = '\n- 后台迟到期间追加'
const NOTE_A_EXTERNAL_SUFFIX = '\n- 外部版本追加（换版）'
const EXPECTED_WRITES = ['PUT /api/notes/*']

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    'thread-a': { type: 'string' },
    'thread-b': { type: 'string' },
    'note-a': { type: 'string' },
    out: { type: 'string' },
    label: { type: 'string', default: 'switch' },
    cycles: { type: 'string', default: '2' },
    'timeout-ms': { type: 'string', default: '30000' },
    'late-arrival': { type: 'boolean', default: true },
    'external-revision': { type: 'boolean', default: true },
  },
})

const origin = values.url?.replace(/\/+$/, '')
const threadA = values['thread-a']
const threadB = values['thread-b']
const noteA = values['note-a']
const outDir = values.out
const label = values.label
const cycles = Number(values.cycles)
const timeoutMs = Number(values['timeout-ms'])
const lateArrivalEnabled = values['late-arrival'] !== false
const externalRevisionEnabled = values['external-revision'] !== false

if (!origin || !threadA || !threadB || !noteA || !outDir) {
  console.error(
    'USAGE: switch-journey.mjs --url <origin> --thread-a <id> --thread-b <id> --note-a <id> --out <dir>',
  )
  process.exit(2)
}
if (!Number.isInteger(cycles) || cycles < 1) {
  console.error('BLOCKED: --cycles must be a whole number >= 1')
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

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

async function apiJson(path, init = {}) {
  const response = await fetch(`${origin}${path}`, {
    ...init,
    headers: { 'content-type': 'application/json', ...(init.headers ?? {}) },
  })
  const text = await response.text()
  let body = null
  try {
    body = text ? JSON.parse(text) : null
  } catch {
    body = { raw: text }
  }
  if (!response.ok) {
    throw new Error(`${init.method ?? 'GET'} ${path} -> ${response.status}: ${text.slice(0, 200)}`)
  }
  return body
}

const executablePath = process.env.ZHIFAN_CHROMIUM_EXECUTABLE || cachedChromium() || undefined
const browser = await chromium.launch({
  executablePath,
  args: ['--force-prefers-reduced-motion'],
})

const pageErrors = []
const networkErrors = []
const httpErrors = []
const modelUnavailableHttp = []
const apiRequests = []
const externalRequests = []
const observations = {}
let snapshot = null
let journeyError = null
let step = 'launch'
let heldGate = null
let armLateRead = false
let page = null
let cycleRecords = []

function fail(stepName, error) {
  journeyError = journeyError ?? {
    kind: 'driver-error',
    step: stepName,
    message: String(error?.message ?? error),
  }
}

try {
  const context = await browser.newContext({
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
  })
  page = await context.newPage()
  const pageOrigin = new URL(origin).origin
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.origin !== pageOrigin) {
      externalRequests.push({ method: request.method(), url: request.url(), origin: url.origin })
      return
    }
    if (!url.pathname.startsWith('/api/') && url.pathname !== '/health') return
    apiRequests.push({ method: request.method(), path: url.pathname + url.search, origin: url.origin })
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
    const url = new URL(response.url())
    // The no-model path answers 503 MODEL_NOT_CONFIGURED on endpoints that ask
    // whether a model is usable. That is this run's expected condition, kept
    // apart from a broken request; the page-side reason is still recorded.
    const asksForModel = url.searchParams.get('checkModel') === 'true'
    if (status === 503 && asksForModel) {
      modelUnavailableHttp.push({ path: url.pathname, status })
      return
    }
    httpErrors.push({ url: response.url(), status })
  })

  // The controlled late background read: hold one `entry-extras` request until
  // the driver has typed into the note after returning to thread A.
  await page.route('**/api/study-threads/*/entry-extras', async (route) => {
    const request = route.request()
    if (!armLateRead || heldGate) {
      await route.continue()
      return
    }
    armLateRead = false
    const path = new URL(request.url()).pathname
    let release
    const released = new Promise((resolve) => {
      release = resolve
    })
    heldGate = { route, request, path, released, release }
    heldGate.armedAtWall = Date.now()
    await released
    heldGate.releasedAtWall = Date.now()
    await route.continue().catch(() => {})
    heldGate.continuedAtWall = Date.now()
  })

  await page.addInitScript({ content: stateProbeSource() })

  const markerMs = async (kind, name, detail = null) =>
    page.evaluate(
      ([k, n, d]) => window.__zhifanStateContinuityMark(k, n, d),
      [kind, name, detail],
    )

  const observe = async (name) => {
    await page.waitForFunction(
      () => {
        const current = window.__zhifanStateContinuityCurrent
          ? window.__zhifanStateContinuityCurrent()
          : null
        return Boolean(current && current.facts)
      },
      null,
      { timeout: timeoutMs },
    )
    const current = await page.evaluate(() => window.__zhifanStateContinuityCurrent())
    observations[name] = { name, atMs: current.atMs, facts: current.facts }
    return observations[name]
  }

  const waitView = async (view) => {
    await page.waitForFunction(
      (expected) => {
        const body = document.querySelector('[data-testid="workbench-view-body"]')
        return Boolean(body) && body.getAttribute('data-view') === expected
      },
      view,
      { timeout: timeoutMs },
    )
  }

  const waitWorkbench = async (threadId) => {
    await page.waitForSelector('h1[data-thread-revision]', { state: 'visible', timeout: timeoutMs })
    await page.waitForSelector('[data-testid="workbench-view-body"]', {
      state: 'visible',
      timeout: timeoutMs,
    })
    await page.waitForFunction(
      (expected) => {
        const match = /^\/threads\/([^/]+)/.exec(window.location.pathname)
        if (!match) return false
        try {
          return decodeURIComponent(match[1]) === expected
        } catch {
          return match[1] === expected
        }
      },
      threadId,
      { timeout: timeoutMs },
    )
  }

  const clickThreadLink = async (threadId) => {
    const href = `/threads/${encodeURIComponent(threadId)}`
    const link = page.locator(`a[href="${href}"]`).first()
    await link.waitFor({ state: 'visible', timeout: timeoutMs })
    await link.click({ timeout: timeoutMs })
  }

  const goToThreadList = async () => {
    await page.goBack({ waitUntil: 'domcontentloaded' }).catch(() => null)
    await page.waitForFunction(() => window.location.pathname === '/threads', null, {
      timeout: timeoutMs,
    })
    await page.waitForSelector('a[href^="/threads/"]', { state: 'visible', timeout: timeoutMs })
  }

  const clickViewTab = async (view) => {
    const tab = page.locator(`[role="tab"][data-testid="workbench-view-${view}"]`).first()
    await tab.waitFor({ state: 'visible', timeout: timeoutMs })
    await tab.click({ timeout: timeoutMs })
    await waitView(view)
  }

  const openSourceCompare = async () => {
    const toggle = page
      .locator('button', { hasText: '原文对照' })
      .filter({ hasNotText: '收起' })
      .first()
    await toggle.waitFor({ state: 'visible', timeout: timeoutMs })
    await toggle.click({ timeout: timeoutMs })
    await page.waitForSelector('[data-testid="explainer-source-compare"]', {
      state: 'visible',
      timeout: timeoutMs,
    })
    await page.waitForSelector(
      '[data-testid="explainer-source-compare"] [data-reading-body-status="loaded"]',
      { timeout: timeoutMs },
    )
    await page.waitForFunction(
      () =>
        document.querySelectorAll(
          '[data-testid="explainer-source-compare"] [data-reading-block]',
        ).length >= 4,
      null,
      { timeout: timeoutMs },
    )
  }

  const waitNoteReady = async () => {
    await page.waitForSelector('#artifact-note-body', { state: 'visible', timeout: timeoutMs })
    await page.waitForFunction(
      () => {
        const textarea = document.querySelector('#artifact-note-body')
        return Boolean(textarea) && typeof textarea.value === 'string'
      },
      null,
      { timeout: timeoutMs },
    )
    await sleep(250)
  }

  const waitSaved = async () => {
    await page.waitForFunction(
      () => {
        const status = document.querySelector('[data-testid="draft-save-status"]')
        return Boolean(status) && /已自动保存/.test(String(status.textContent || ''))
      },
      null,
      { timeout: timeoutMs },
    )
  }

  const focusNoteEnd = async () => {
    await page.locator('#artifact-note-body').click({ timeout: timeoutMs })
    await page.keyboard.press('Control+End')
  }

  step = 'open-thread-list'
  await page.goto(`${origin}/threads`, { waitUntil: 'domcontentloaded' })
  await page.waitForSelector('a[href^="/threads/"]', { state: 'visible', timeout: timeoutMs })

  // --- Thread A: the state a return is expected to bring back -----------------
  step = 'setup-open-a'
  await clickThreadLink(threadA)
  await waitWorkbench(threadA)
  await waitView('model')

  step = 'setup-source'
  await openSourceCompare()
  const blockCount = await page
    .locator('[data-testid="explainer-source-compare"] [data-reading-block]')
    .count()
  await page
    .locator('[data-testid="explainer-source-compare"] [data-reading-block]')
    .nth(Math.min(3, blockCount - 1))
    .scrollIntoViewIfNeeded()
  await sleep(350)
  const sourceBefore = await observe('source-before')

  step = 'setup-note'
  await clickViewTab('pitfall')
  await waitNoteReady()
  await focusNoteEnd()
  await page.keyboard.insertText(NOTE_A_TEXT)
  await waitSaved()
  await focusNoteEnd()
  await page.keyboard.press('Shift+Home')
  await sleep(150)
  const pitfallBefore = await observe('pitfall-before')

  step = 'setup-practice'
  await markerMs('step', 'setup-practice-arm')
  await clickViewTab('quiz')
  await sleep(450)
  const practiceBefore = await observe('practice-before')
  await clickViewTab('pitfall')
  await sleep(200)

  cycleRecords = []
  let previousFinal = null

  for (let cycle = 0; cycle < cycles; cycle += 1) {
    const cycleStart = cycle
    step = `cycle-${cycleStart}-leave`
    await goToThreadList()
    await clickThreadLink(threadB)
    await waitWorkbench(threadB)
    await page.waitForFunction(
      () => {
        const body = document.querySelector('[data-testid="workbench-view-body"]')
        return Boolean(body) && body.getAttribute('data-view') !== null
      },
      null,
      { timeout: timeoutMs },
    )
    await sleep(250)
    const bEntry = await observe(`cycle-${cycleStart}-b-entry`)

    if (cycle === 0) {
      step = 'cycle-0-thread-b-draft'
      await clickViewTab('pitfall')
      await waitNoteReady()
      await focusNoteEnd()
      await page.keyboard.insertText(NOTE_B_TEXT)
      await waitSaved()
      await focusNoteEnd()
      await sleep(150)
      await observe('cycle-0-b-pitfall')
    }

    let externalRevision = null
    if (cycle === 0 && externalRevisionEnabled) {
      step = 'cycle-0-external-revision'
      const note = await apiJson(`/api/notes/${encodeURIComponent(noteA)}`)
      const record = note.note ?? note
      const beforeRevision = record.revision
      const body = `${NOTE_A_TEXT}${NOTE_A_EXTERNAL_SUFFIX}`
      const written = await apiJson(`/api/notes/${encodeURIComponent(noteA)}`, {
        method: 'PUT',
        body: JSON.stringify({
          expectedRevision: beforeRevision,
          idempotencyKey: `lc05-external-${Date.now()}`,
          bodyMarkdown: body,
        }),
      })
      const after = written.note ?? written
      externalRevision = {
        noteId: noteA,
        beforeRevision,
        afterRevision: after.revision ?? null,
        body,
      }
      await markerMs('content-revision', 'note-a-external-put', externalRevision)
    }

    // Arm the controlled late read before returning: the entry-extras request
    // fires once the workbench's first screen exists.
    let heldWaiter = null
    if (cycle === 0 && lateArrivalEnabled) {
      step = 'cycle-0-arm-late-read'
      armLateRead = true
      heldWaiter = new Promise((resolve) => {
        const poll = () => {
          if (heldGate) resolve(heldGate)
          else setTimeout(poll, 50)
        }
        poll()
      })
    }

    step = `cycle-${cycleStart}-return`
    const returnArmMs = await markerMs('step', `cycle-${cycleStart}-return-arm`)
    await goToThreadList()
    await clickThreadLink(threadA)
    await waitWorkbench(threadA)
    await sleep(400)
    const onReturn = await observe(`cycle-${cycleStart}-return`)

    const baseline = cycle === 0 ? pitfallBefore : previousFinal
    if (!baseline) throw new Error(`cycle ${cycle} has no leave-baseline observation`)

    let practiceAfter = null
    let sourceAfterReturn = null
    let sourceReopened = null
    let sourceOpenArmMs = null
    let practiceArmMs = null
    let late = null

    if (cycle === 0) {
      step = 'cycle-0-practice-after'
      practiceArmMs = await markerMs('step', 'cycle-0-practice-arm')
      await clickViewTab('quiz')
      await sleep(450)
      practiceAfter = await observe('cycle-0-practice-after')

      step = 'cycle-0-source-after-return'
      await clickViewTab('model')
      await sleep(300)
      sourceAfterReturn = await observe('cycle-0-source-after-return')
      // Opening the source panel before the held entry-extras is released would
      // wait on the seed read the gate is holding, so the reopen comes after.

      step = 'cycle-0-late-arrival'
      await clickViewTab('pitfall')
      await waitNoteReady()
      await focusNoteEnd()
      await page.keyboard.insertText(NOTE_A_LATE_SUFFIX)
      await page.keyboard.press('Shift+Home')
      await sleep(200)
      const beforeLate = await observe('cycle-0-before-late-arrival')
      const held =
        heldWaiter && (await Promise.race([heldWaiter, sleep(5000).then(() => null)]))
      if (held && held.released) {
        const responsePromise = page
          .waitForResponse(
            (response) => new URL(response.url()).pathname === held.path,
            { timeout: timeoutMs },
          )
          .catch(() => null)
        await markerMs('late-arrival', held.path)
        held.release()
        await responsePromise
        await sleep(450)
        await markerMs('late-arrival-settled', held.path)
        const afterLate = await observe('cycle-0-after-late-arrival')
        late = {
          observed: true,
          heldPath: held.path,
          before: beforeLate,
          after: afterLate,
          releasedAtWall: held.releasedAtWall ?? null,
          continuedAtWall: held.continuedAtWall ?? null,
        }
      } else {
        late = { observed: false, reason: 'entry-extras-not-requested', before: null, after: null }
      }
      step = 'cycle-0-source-reopen'
      await clickViewTab('model')
      await sleep(250)
      sourceOpenArmMs = await markerMs('step', 'cycle-0-source-open-arm')
      await openSourceCompare()
      await sleep(350)
      sourceReopened = await observe('cycle-0-source-reopened')

      step = 'cycle-0-final-save'
      await clickViewTab('pitfall')
      await waitNoteReady()
      await waitSaved()
      await sleep(200)
    } else {
      step = `cycle-${cycleStart}-source-after-return`
      await clickViewTab('model')
      await sleep(250)
      sourceAfterReturn = await observe(`cycle-${cycleStart}-source-after-return`)
      sourceOpenArmMs = await markerMs('step', `cycle-${cycleStart}-source-open-arm`)
      await openSourceCompare()
      await sleep(300)
      sourceReopened = await observe(`cycle-${cycleStart}-source-reopened`)

      step = `cycle-${cycleStart}-settle`
      await clickViewTab('pitfall')
      await waitNoteReady()
      await waitSaved()
      await sleep(200)
    }

    const final = await observe(`cycle-${cycleStart}-final`)
    cycleRecords.push({
      cycle: cycleStart,
      baseline,
      onReturn,
      bEntry,
      practiceBefore: cycle === 0 ? practiceBefore : null,
      practiceAfter,
      practiceArmMs,
      sourceBefore,
      sourceAfterReturn,
      sourceReopened,
      sourceOpenArmMs,
      late,
      externalRevision,
      returnArmMs,
      final,
    })
    previousFinal = final
  }

  step = 'stop-probe'
  snapshot = await page.evaluate(() => {
    window.__zhifanStateContinuityStop()
    return window.__zhifanStateContinuitySnapshot()
  })
} catch (error) {
  fail(step, error)
  try {
    snapshot = await page?.evaluate?.(() => {
      if (window.__zhifanStateContinuityStop) window.__zhifanStateContinuityStop()
      return window.__zhifanStateContinuitySnapshot
        ? window.__zhifanStateContinuitySnapshot()
        : null
    })
  } catch {
    // A page that is already gone cannot hand back a snapshot.
  }
} finally {
  await browser.close()
}

const samples = framesToStateSamples(snapshot?.frames ?? [])
const events = buildEventTimeline(snapshot?.activations ?? [], snapshot?.markers ?? [])

function firstActivation(predicate, afterMs) {
  return (
    (snapshot?.activations ?? [])
      .filter((event) => event?.isTrusted === true && Number.isFinite(event.atMs))
      .filter((event) => event.atMs >= afterMs)
      .filter(predicate)
      .sort((a, b) => a.atMs - b.atMs)[0] ?? null
  )
}

const cycleReports = []
for (const record of cycleRecords) {
  const baselineState = extractState(record.baseline.facts)
  const onReturnState = extractState(record.onReturn.facts)
  const serverNote = record.externalRevision
    ? { body: record.externalRevision.body, revision: record.externalRevision.afterRevision }
    : null
  const returnReport = describeReturn({
    before: baselineState,
    after: onReturnState,
    serverNote,
  })
  const returnActivation = firstActivation(
    (event) => event.onThreadLink?.threadId === threadA,
    record.returnArmMs,
  )
  const returnTiming = firstRestoredMs(samples, {
    fromMs: returnActivation ? returnActivation.atMs : record.returnArmMs,
    toMs: record.onReturn.atMs,
    baseline: baselineState,
    dimensions: ['view', 'noteDraft', 'focus', 'selection'],
    serverNote,
  })

  let sourceOnReturn = null
  let sourceReopen = null
  let sourceReopenTiming = { byDimension: { sourceAnchor: null }, allRestoredAtMs: null }
  if (record.sourceAfterReturn) {
    sourceOnReturn = describeDimensionRestore(
      'sourceAnchor',
      extractState(record.sourceBefore.facts),
      extractState(record.sourceAfterReturn.facts),
    )
  }
  if (record.sourceReopened) {
    sourceReopen = describeDimensionRestore(
      'sourceAnchor',
      extractState(record.sourceBefore.facts),
      extractState(record.sourceReopened.facts),
    )
    const sourceActivation = firstActivation(
      (event) => event.onSourceToggle === true,
      record.sourceOpenArmMs ?? record.returnArmMs,
    )
    sourceReopenTiming = firstRestoredMs(samples, {
      fromMs: sourceActivation ? sourceActivation.atMs : record.sourceOpenArmMs ?? record.returnArmMs,
      toMs: record.sourceReopened.atMs,
      baseline: extractState(record.sourceBefore.facts),
      dimensions: ['sourceAnchor'],
    })
  }

  let practiceReport = null
  let practiceTiming = { byDimension: { practice: null }, allRestoredAtMs: null }
  if (record.practiceAfter && record.practiceBefore) {
    practiceReport = describeDimensionRestore(
      'practice',
      extractState(record.practiceBefore.facts),
      extractState(record.practiceAfter.facts),
    )
    const practiceActivation = firstActivation(
      (event) => event.onViewTab?.viewId === 'quiz',
      record.practiceArmMs ?? record.returnArmMs,
    )
    practiceTiming = firstRestoredMs(samples, {
      fromMs: practiceActivation ? practiceActivation.atMs : record.practiceArmMs ?? record.returnArmMs,
      toMs: record.practiceAfter.atMs,
      baseline: extractState(record.practiceBefore.facts),
      dimensions: ['practice'],
    })
  }

  const dimensions = { ...returnReport.dimensions }
  if (sourceReopen) {
    dimensions.sourceAnchor = { ...sourceReopen, onReturn: sourceOnReturn }
  }
  if (practiceReport) dimensions.practice = practiceReport

  let lateArrival = {
    observed: false,
    reason: record.late?.reason ?? 'not-attempted',
    inert: null,
    violations: [],
    layoutShiftPx: null,
  }
  if (record.late?.observed && record.late.before && record.late.after) {
    const judgement = judgeBackgroundArrival({
      before: record.late.before.facts,
      after: record.late.after.facts,
      arrival: { kind: 'background-late', label: record.late.heldPath },
    })
    const cause = classifyWindowChange({
      fromMs: record.late.before.atMs,
      toMs: record.late.after.atMs,
      events,
    })
    lateArrival = {
      observed: true,
      heldPath: record.late.heldPath,
      cause: cause.cause,
      inert: judgement.inert,
      violations: judgement.violations,
      layoutShiftPx: judgement.layoutShiftPx,
      beforeAtMs: record.late.before.atMs,
      afterAtMs: record.late.after.atMs,
      judgement,
    }
  }

  const windowCause = classifyWindowChange({
    fromMs: record.baseline.atMs,
    toMs: record.onReturn.atMs,
    events,
    contentRevision: Boolean(record.externalRevision),
  })
  const returnLayout = measureLayoutShift(record.baseline.facts, record.onReturn.facts, {
    tolerancePx: 8,
  })

  cycleReports.push({
    cycle: record.cycle,
    outcome: returnReport.outcome,
    contentRevised: returnReport.contentRevised,
    contentRevision: returnReport.contentRevision,
    returnWindowCause: windowCause.cause,
    dimensions,
    restored: returnReport.restored,
    notRestored: returnReport.notRestored,
    unobservable: returnReport.unobservable,
    restoreMs: {
      view: returnTiming.byDimension.view ?? null,
      noteDraft: returnTiming.byDimension.noteDraft ?? null,
      focus: returnTiming.byDimension.focus ?? null,
      selection: returnTiming.byDimension.selection ?? null,
      sourceAnchor: sourceReopenTiming.byDimension.sourceAnchor ?? null,
      practice: practiceTiming.byDimension.practice ?? null,
      allRestoredAtMs: returnTiming.allRestoredAtMs,
    },
    returnActivation: returnActivation
      ? { atMs: returnActivation.atMs, type: returnActivation.type }
      : null,
    observations: {
      baselineAtMs: record.baseline.atMs,
      onReturnAtMs: record.onReturn.atMs,
      sourceBeforeAtMs: record.sourceBefore?.atMs ?? null,
      sourceAfterReturn: sourceOnReturn,
      sourceReopened: sourceReopen,
      practice: practiceReport,
      finalAtMs: record.final.atMs,
    },
    externalRevision: record.externalRevision,
    lateArrival,
    layoutShiftPx: returnLayout.maxShiftPx,
    layoutShift: returnLayout,
    events: events.filter(
      (event) => event.atMs >= record.baseline.atMs && event.atMs <= record.final.atMs,
    ),
  })
}

const requests = [...apiRequests, ...externalRequests]
const requestsAudit = auditRequests(requests, { origin: new URL(origin).origin, expectedWrites: EXPECTED_WRITES })

const failureReasons = []
if (!snapshot) failureReasons.push('no-snapshot')
if (pageErrors.length > 0) failureReasons.push('page-error')
if (networkErrors.length > 0) failureReasons.push('network-error')
if (httpErrors.length > 0) failureReasons.push('http-error')
if (journeyError) failureReasons.push(journeyError.kind)
if (requestsAudit.unexpectedWrites.length > 0) failureReasons.push('unexpected-write')
if (requestsAudit.modelCalls.length > 0) failureReasons.push('model-call')
if (requestsAudit.externalRequests.length > 0) failureReasons.push('external-request')

const report = {
  schemaVersion: 1,
  issue: 1245,
  label,
  status: failureReasons.length === 0 ? 'COMPLETED' : 'FAILED',
  failureReasons,
  threads: { a: threadA, b: threadB, noteA },
  cycles: cycleReports,
  lateArrival: cycleReports[0]?.lateArrival ?? null,
  events,
  observations: Object.fromEntries(
    Object.entries(observations).map(([name, value]) => [
      name,
      {
        atMs: value.atMs,
        state: extractState(value.facts),
      },
    ]),
  ),
  requests,
  expectedWrites: EXPECTED_WRITES,
  requestsAudit,
  diagnostics: {
    pageErrors,
    networkErrors,
    httpErrors,
    modelUnavailableHttp,
    externalRequests,
    journeyError,
    probeError: snapshot?.probeError ?? null,
    markerCount: snapshot?.markers?.length ?? 0,
    activationCount: snapshot?.activations?.length ?? 0,
    sampleCount: samples.length,
    noteTexts: { a: NOTE_A_TEXT, aLateSuffix: NOTE_A_LATE_SUFFIX, aExternalSuffix: NOTE_A_EXTERNAL_SUFFIX, b: NOTE_B_TEXT },
  },
  measurementBoundary: {
    measured:
      'view, 原文 paragraph anchor and scroll, 坑点笔记 draft/selection/focus, 巩固测验 surface and the note revision across a real thread round trip',
    clocks: 'every duration comes from the page performance.now() clock; the driver wall clock is correlation only',
    controlled: [
      'controlled-late-read: one GET entry-extras request is held by a Playwright route gate and released after the learner returns to typing',
      'controlled-content-revision: thread A note body is changed through the public API while the learner is on thread B',
    ],
    noModelPath:
      'no provider configured; 讲解 and 练习 content is not observable in this baseline and is reported with its blocked reason instead of being counted as restored',
    excluded:
      'Windows WebView2 and desktop IPC, a configured provider, real model generation, cold start, and any machine other than this one',
  },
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
  threadA,
  threadB,
  noteA,
  viewport: { width: 1440, height: 900 },
  reducedMotion: true,
  cycles,
  timeoutMs,
  lateArrivalEnabled,
  externalRevisionEnabled,
  noteTexts: report.diagnostics.noteTexts,
}

await writeFile(join(outDir, 'snapshot.json'), JSON.stringify(snapshot ?? {}, null, 2) + '\n')
await writeFile(join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n')
await writeFile(join(outDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n')

console.log(
  JSON.stringify({
    label,
    status: report.status,
    failureReasons,
    cycles: cycleReports.map((cycle) => ({
      cycle: cycle.cycle,
      outcome: cycle.outcome,
      contentRevised: cycle.contentRevised,
      cause: cycle.returnWindowCause,
      restored: cycle.restored,
      notRestored: cycle.notRestored,
      unobservable: cycle.unobservable,
      restoreMs: cycle.restoreMs,
      lateArrival: {
        observed: cycle.lateArrival.observed,
        inert: cycle.lateArrival.inert,
        violations: cycle.lateArrival.violations,
        layoutShiftPx: cycle.lateArrival.layoutShiftPx,
      },
    })),
    requests: requestsAudit.total,
    writes: requestsAudit.writes.length,
    unexpectedWrites: requestsAudit.unexpectedWrites.length,
    modelCalls: requestsAudit.modelCalls.length,
    externalRequests: requestsAudit.externalRequests.length,
    pageErrors: pageErrors.length,
    networkErrors: networkErrors.length,
    httpErrors: httpErrors.length,
    modelUnavailableHttp: modelUnavailableHttp.length,
  }),
)

if (failureReasons.length > 0) process.exit(1)
process.exit(0)
