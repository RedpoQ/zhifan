// Drive one controlled explainer replay on a real Chromium (#1243).
//
// The driver only presses the learner's own controls and reads back DOM facts
// through `probe.mjs`; `explainer.mjs` owns the judgement. The backend runs the
// real application against `fake_model_backend.py`, whose queue this driver arms
// before each step. No real provider is configured or called.
import { existsSync, readFileSync, readdirSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import { buildExplainerReport, EXPLAINER_SCENARIOS } from './explainer.mjs'
import { probeSource } from './probe.mjs'

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    'backend-url': { type: 'string' },
    'document-id': { type: 'string' },
    'unit-id': { type: 'string' },
    scenario: { type: 'string' },
    reading: { type: 'string', default: '' },
    fixture: { type: 'string', default: new URL('./explainer-fixture.json', import.meta.url).pathname },
    out: { type: 'string' },
    label: { type: 'string', default: 'explainer' },
    'timeout-ms': { type: 'string', default: '20000' },
    'press-delay-ms': { type: 'string', default: '300' },
  },
})

const origin = values.url?.replace(/\/+$/, '')
const backendUrl = values['backend-url']?.replace(/\/+$/, '')
const documentId = values['document-id']
const unitId = values['unit-id']
const scenario = values.scenario
const outDir = values.out
const label = values.label
const timeoutMs = Number(values['timeout-ms'])
const pressDelayMs = Number(values['press-delay-ms'])
const fixture = JSON.parse(readFileSync(values.fixture, 'utf8'))
const reading = values.reading
  .split('\n')
  .map((line) => line.trim())
  .filter(Boolean)

if (!origin || !backendUrl || !documentId || !unitId || !scenario || !outDir) {
  console.error(
    'USAGE: explainer-journey.mjs --url <origin> --backend-url <url> --document-id <id> --unit-id <id> --scenario <name> --out <dir>',
  )
  process.exit(2)
}
if (!EXPLAINER_SCENARIOS[scenario]) {
  console.error(`UNKNOWN scenario: ${scenario}`)
  process.exit(2)
}

const PLAYWRIGHT = process.env.ZHIFAN_PLAYWRIGHT_ENTRY
const playwrightModule = PLAYWRIGHT
  ? await import(pathToFileURL(PLAYWRIGHT).href)
  : await import('playwright')
const chromium = playwrightModule.chromium ?? playwrightModule.default?.chromium
if (!chromium) throw new Error(`playwright entry has no chromium: ${PLAYWRIGHT ?? 'playwright'}`)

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
  args: ['--force-prefers-reduced-motion'],
})

const pageErrors = []
const networkErrors = []
const httpErrors = []
const modelUnavailableHttp = []
const apiRequests = []
const externalRequests = []
let snapshot = null
let deadlineMs = null
let journeyError = null

const expectedFor = (name) => {
  const v1 = fixture.expected.v1
  const v2 = fixture.expected.v2
  const staticExpected = fixture.expected.static
  if (name === 'regenerate') {
    return { preview: v2.preview, full: v2.full, old: v1.full, reading }
  }
  if (name === 'failure' || name === 'cancel') {
    return { preview: v2.preview, full: v2.full, old: v1.full, reading }
  }
  if (name === 'static') {
    return { preview: staticExpected.preview, full: staticExpected.full, old: [], reading }
  }
  return { preview: v1.preview, full: v1.full, old: [], reading }
}
const expected = expectedFor(scenario)
const expectedInteractive =
  typeof EXPLAINER_SCENARIOS[scenario].interactiveDefault === 'boolean'
    ? EXPLAINER_SCENARIOS[scenario].interactiveDefault
    : true
const needsSeed =
  scenario === 'regenerate' ||
  scenario === 'cache-hit' ||
  scenario === 'failure' ||
  scenario === 'cancel'

async function configureFake(body) {
  const response = await fetch(`${backendUrl}/__fake/config`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ enabled: true, resetCalls: true, ...body }),
  })
  if (!response.ok) throw new Error(`fake config failed: ${response.status}`)
  return response.json()
}

async function fakeState() {
  const response = await fetch(`${backendUrl}/__fake/state`)
  if (!response.ok) throw new Error(`fake state failed: ${response.status}`)
  return response.json()
}

async function backendJson(path) {
  const response = await fetch(`${backendUrl}${path}`)
  let body = null
  try {
    body = await response.json()
  } catch {
    body = null
  }
  return { status: response.status, body }
}

const normalise = (text) => String(text || '').replace(/\s+/g, ' ').trim()

function waitBodyText(page, sentences, timeout = timeoutMs) {
  const wanted = sentences.map(normalise).filter(Boolean)
  return page.waitForFunction(
    (expectedSentences) => {
      const body = document.querySelector('[data-testid="explainer-reading-body"]')
      if (!body) return false
      const text = String(body.textContent || '').replace(/\s+/g, ' ')
      return expectedSentences.every((sentence) => text.includes(sentence))
    },
    wanted,
    { timeout },
  )
}

async function openWorkbench(page) {
  await page.goto(`${origin}/analysis/${encodeURIComponent(documentId)}`, {
    waitUntil: 'domcontentloaded',
  })
  const startButton = page.locator('[data-testid^="start-unit-study-"]').first()
  await startButton.waitFor({ state: 'visible', timeout: timeoutMs })
  if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
  await startButton.click({ timeout: timeoutMs })
  await page.waitForSelector('h1[data-thread-revision]', { timeout: timeoutMs })
  await page.waitForSelector('[data-testid="workbench-view-body"]', { timeout: timeoutMs })
  await page.waitForFunction(
    () => !document.querySelector('[data-testid="explainer-model-loading"]'),
    null,
    { timeout: timeoutMs },
  )
  const url = page.url()
  const match = url.match(/\/threads\/([^/?#]+)/)
  return match ? decodeURIComponent(match[1]) : null
}

async function seedV1() {
  await configureFake({ queue: [{ kind: 'v1' }], resetCalls: true })
  const context = await browser.newContext({
    locale: 'zh-CN',
    viewport: { width: 1440, height: 900 },
  })
  try {
    const page = await context.newPage()
    await openWorkbench(page)
    const generate = page.locator('button', { hasText: '生成本节讲解' }).first()
    await generate.waitFor({ state: 'visible', timeout: timeoutMs })
    await generate.click({ timeout: timeoutMs })
    await waitBodyText(page, fixture.expected.v1.full)
  } finally {
    await context.close()
  }
}

async function readThread(threadId) {
  if (!threadId) return null
  const response = await backendJson(`/api/study-threads/${encodeURIComponent(threadId)}`)
  if (response.status !== 200 || !response.body) return null
  return response.body.thread ?? response.body
}

async function buildVerification(threadId, beforeRevision) {
  const state = await fakeState()
  const thread = await readThread(threadId)
  const sourceRef = thread?.sourceRef ?? null
  const source = {
    unitBound: Boolean(
      sourceRef &&
        sourceRef.documentId === documentId &&
        sourceRef.learningUnitId === unitId,
    ),
    threadSourceRef: sourceRef,
  }

  const envelopeResponse = await backendJson(
    `/api/artifacts/explainers?studyThreadId=${encodeURIComponent(threadId ?? '')}`,
  )
  let artifact = null
  let readback = null
  if (envelopeResponse.status === 200 && envelopeResponse.body?.artifact) {
    const envelope = envelopeResponse.body
    const item = envelope.artifact
    const document = item.document ?? {}
    const bodyParts = [
      document.summaryMarkdown,
      document.textAlternative,
      ...(Array.isArray(document.steps)
        ? document.steps.map((step) => `${step.label ?? ''} ${step.text ?? ''}`.trim())
        : []),
    ].filter((part) => typeof part === 'string' && part.trim())
    artifact = {
      artifactId: item.artifactId ?? item.id ?? null,
      revision: Number(item.revision),
      complexity: envelope.complexity ?? document.complexity ?? null,
    }
    readback = {
      httpStatus: envelopeResponse.status,
      envelopeStatus: envelope.status ?? null,
      artifactId: artifact.artifactId,
      revision: artifact.revision,
      summaryMarkdown: typeof document.summaryMarkdown === 'string' ? document.summaryMarkdown : null,
      bodyText: bodyParts.join('\n'),
    }
  }

  let session = null
  if (EXPLAINER_SCENARIOS[scenario].requiresSession) {
    const sessionResponse = await backendJson(
      `/api/artifacts/explainers/sessions?studyThreadId=${encodeURIComponent(threadId ?? '')}`,
    )
    if (sessionResponse.status === 200 && sessionResponse.body?.sessionId) {
      const row = sessionResponse.body
      session = {
        sessionId: row.sessionId,
        state: row.state,
        artifactId: row.artifactId ?? null,
        artifactRevision: row.artifactRevision ?? null,
        regenerate: Boolean(row.regenerate),
        forceInteractive: Boolean(row.forceInteractive),
      }
    }
  }

  const calls = Array.isArray(state.calls) ? state.calls : []
  return {
    session,
    artifact,
    readback,
    source,
    version: beforeRevision == null ? {} : { beforeRevision },
    model: {
      calls: calls.length,
      retries: Math.max(0, calls.length - 1),
      actions: calls.map((call) => call.action ?? 'unknown'),
      tokenAvailability: state.tokenAvailability,
    },
  }
}

try {
  if (needsSeed) await seedV1()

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
    const url = new URL(response.url())
    if (status === 503 && url.searchParams.get('checkModel') === 'true') {
      modelUnavailableHttp.push({ path: url.pathname, status })
      return
    }
    httpErrors.push({ url: response.url(), status })
  })
  await page.addInitScript({ content: probeSource() })

  if (scenario === 'no-model') {
    await configureFake({ enabled: false, queue: [], resetCalls: true })
  }
  const threadId = await openWorkbench(page)
  let beforeRevision = null

  if (scenario === 'no-model') {
    await page
      .locator('[data-testid="explainer-model-blocked"], [data-testid="explainer-model-blocked-local"]')
      .first()
      .waitFor({ state: 'visible', timeout: timeoutMs })
    await page.waitForTimeout(300)
  } else if (scenario === 'cache-hit') {
    await configureFake({ queue: [], resetCalls: true })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(200)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    await page.waitForTimeout(150)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(100)
  } else if (scenario === 'failure') {
    await waitBodyText(page, expected.old)
    await configureFake({ queue: [{ kind: 'error' }], resetCalls: true })
    await page.locator('button', { hasText: '重新生成' }).first().click({ timeout: timeoutMs })
    await page.locator('[data-testid="explainer-failure"]').first().waitFor({
      state: 'visible',
      timeout: timeoutMs,
    })
    await waitBodyText(page, expected.old)
    await page.waitForTimeout(400)
  } else if (scenario === 'cancel') {
    await waitBodyText(page, expected.old)
    await configureFake({
      queue: [{ kind: 'v2', delayMs: 900, previewDelayMs: 800 }],
      resetCalls: true,
    })
    await page.locator('button', { hasText: '重新生成' }).first().click({ timeout: timeoutMs })
    const cancel = page.locator('[data-testid="explainer-cancel-generate"]').first()
    await cancel.waitFor({ state: 'visible', timeout: timeoutMs })
    await page.waitForTimeout(250)
    await cancel.click({ timeout: timeoutMs })
    await page.waitForFunction(
      () => !document.querySelector('[data-testid="explainer-cancel-generate"]'),
      null,
      { timeout: timeoutMs },
    )
    await waitBodyText(page, expected.old)
    // Stay long enough for the delayed fake response to arrive after the cancel;
    // it must not replace the old body or become a live preview.
    await page.waitForTimeout(1900)
    await waitBodyText(page, expected.old)
  } else if (scenario === 'regenerate') {
    await waitBodyText(page, expected.old)
    const before = await backendJson(
      `/api/artifacts/explainers?studyThreadId=${encodeURIComponent(threadId ?? '')}`,
    )
    beforeRevision = before.body?.artifact?.revision ?? null
    await configureFake({
      queue: [{ kind: 'v2', delayMs: 100, previewDelayMs: 700 }],
      resetCalls: true,
    })
    await page.locator('button', { hasText: '重新生成' }).first().click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    await page.waitForTimeout(150)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(100)
  } else if (scenario === 'parallel-reading') {
    await waitBodyText(page, [])
    await configureFake({
      queue: [{ kind: 'v1', delayMs: 100, previewDelayMs: 1400 }],
      resetCalls: true,
    })
    await page.locator('button', { hasText: '生成本节讲解' }).first().click({ timeout: timeoutMs })
    await page.locator('[data-testid="explainer-cancel-generate"]').first().waitFor({
      state: 'visible',
      timeout: timeoutMs,
    })
    await page.waitForTimeout(250)
    const sourceToggle = page
      .locator('button', { hasText: '原文对照' })
      .filter({ hasNotText: '收起' })
      .first()
    await sourceToggle.click({ timeout: timeoutMs })
    await page.waitForSelector('[data-testid="reading-source-text"]', { timeout: timeoutMs })
    await page.waitForTimeout(500)
    const closeToggle = page.locator('button', { hasText: '收起原文对照' }).first()
    if ((await closeToggle.count()) > 0) {
      await closeToggle.click({ timeout: timeoutMs })
    }
    await waitBodyText(page, expected.full)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    await page.waitForTimeout(150)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(100)
  } else if (scenario === 'parallel-note') {
    await waitBodyText(page, [])
    await configureFake({
      queue: [{ kind: 'v1', delayMs: 100, previewDelayMs: 1400 }],
      resetCalls: true,
    })
    await page.locator('button', { hasText: '生成本节讲解' }).first().click({ timeout: timeoutMs })
    await page.locator('[data-testid="explainer-cancel-generate"]').first().waitFor({
      state: 'visible',
      timeout: timeoutMs,
    })
    await page.waitForTimeout(250)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    const editor = page.locator('#artifact-note-body')
    await editor.waitFor({ state: 'visible', timeout: timeoutMs })
    await editor.click({ timeout: timeoutMs })
    await page.waitForTimeout(500)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    await page.waitForTimeout(150)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(100)
  } else {
    // first-generation, blank-preview, retry, static
    await waitBodyText(page, [])
    const kind =
      scenario === 'retry' ? null : scenario === 'static' ? 'static' : 'v1'
    const queue =
      scenario === 'retry'
        ? [{ kind: 'invalid' }, { kind: 'v1', delayMs: 100, previewDelayMs: 600 }]
        : scenario === 'blank-preview'
          ? [{ kind, delayMs: 100, previewDelayMs: 1400 }]
          : [{ kind, delayMs: 100, previewDelayMs: 700 }]
    await configureFake({ queue, resetCalls: true })
    await page.locator('button', { hasText: '生成本节讲解' }).first().click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.locator('[data-testid="workbench-view-pitfall"]').click({ timeout: timeoutMs })
    await page.waitForTimeout(150)
    await page.locator('[data-testid="workbench-view-model"]').click({ timeout: timeoutMs })
    await waitBodyText(page, expected.full)
    await page.waitForTimeout(100)
  }

  deadlineMs = await page.evaluate(() => performance.now())
  snapshot = await page.evaluate(() => {
    window.__zhifanLearningContinuityStop()
    return window.__zhifanLearningContinuitySnapshot()
  })
  snapshot.meta = { entryUrl: page.url(), threadId, apiRequests }

  const verification = await buildVerification(threadId, beforeRevision)
  const report = buildExplainerReport({
    snapshot,
    scenario,
    expected,
    expectedInteractive,
    deadlineMs,
    pageErrors,
    networkErrors,
    httpErrors,
    verification,
    expectedSource: { documentId, learningUnitId: unitId },
  })
  report.diagnostics.modelUnavailableHttp = modelUnavailableHttp
  report.diagnostics.apiRequests = apiRequests
  report.diagnostics.apiWrites = apiRequests.filter((item) => item.method !== 'GET')
  report.diagnostics.externalRequests = externalRequests
  const expectedWrites = report.diagnostics.apiWrites.filter(
    (item) =>
      item.method === 'POST' &&
      (item.path === '/api/study-threads/open-unit' ||
        item.path === '/api/artifacts/explainers/sessions' ||
        /^\/api\/artifacts\/explainers\/sessions\/[^/]+\/cancel$/.test(item.path)),
  )
  report.diagnostics.expectedActionWrites = expectedWrites
  report.diagnostics.unexpectedApiWrites = report.diagnostics.apiWrites.filter(
    (item) => !expectedWrites.includes(item),
  )
  if (report.diagnostics.unexpectedApiWrites.length > 0) {
    journeyError = {
      kind: 'unexpected-app-write',
      message: JSON.stringify(report.diagnostics.unexpectedApiWrites),
    }
  } else if (externalRequests.length > 0) {
    journeyError = { kind: 'external-request', message: JSON.stringify(externalRequests) }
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
    scenario,
    head: process.env.HEAD_SHA ?? null,
    head_tree: process.env.HEAD_TREE ?? null,
    chromium: browser.version(),
    executablePath: executablePath ?? 'playwright-default',
    node: process.version,
    origin,
    backendUrl,
    documentId,
    unitId,
    viewport: { width: 1440, height: 900 },
    reducedMotion: true,
    timeoutMs,
    pressDelayMs,
    fixture: values.fixture,
    controlledReplay: true,
    realProviderCalls: 0,
    verification,
    url: snapshot.meta.entryUrl,
  }
  await writeFile(join(outDir, 'snapshot.json'), JSON.stringify(snapshot, null, 2) + '\n')
  await writeFile(join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n')
  await writeFile(join(outDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n')

  console.log(
    JSON.stringify({
      label,
      scenario,
      outcome: report.outcome,
      activationToSatisfiedMs: report.activationToSatisfiedMs,
      marks: report.marks,
      checks: report.checks,
      taskBlockedMs: report.account?.task.totalMs ?? null,
      workbenchBlockedMs: report.account?.workbench.totalMs ?? null,
      parallel: report.parallel,
      samples: report.sampleCount,
      modelCalls: verification.model.calls,
      pageErrors: pageErrors.length,
      networkErrors: networkErrors.length,
      httpErrors: httpErrors.length,
    }),
  )

  await context.close()
} catch (error) {
  journeyError = journeyError ?? {
    kind: 'driver-error',
    message: String(error?.stack ?? error?.message ?? error),
  }
} finally {
  await browser.close()
}

if (journeyError && !snapshot) {
  await mkdir(outDir, { recursive: true })
  const fallback = buildExplainerReport({
    snapshot: { installedAt: 0, frames: [], activations: [] },
    scenario,
    expected,
    expectedInteractive,
    deadlineMs: 0,
    pageErrors,
    networkErrors,
    httpErrors,
    verification: {},
    expectedSource: { documentId, learningUnitId: unitId },
  })
  fallback.diagnostics.journeyError = journeyError
  fallback.outcome = {
    kind: 'FAILED',
    reason: journeyError.kind,
    atMs: null,
    message: journeyError.message,
  }
  await writeFile(join(outDir, 'snapshot.json'), JSON.stringify({}, null, 2) + '\n')
  await writeFile(join(outDir, 'report.json'), JSON.stringify(fallback, null, 2) + '\n')
  await writeFile(
    join(outDir, 'meta.json'),
    JSON.stringify({ label, scenario, head: process.env.HEAD_SHA ?? null, head_tree: process.env.HEAD_TREE ?? null, journeyError }, null, 2) + '\n',
  )
  console.error(`FAILED: ${journeyError.kind}: ${journeyError.message}`)
  process.exit(1)
}
if (journeyError) {
  console.error(`FAILED: ${journeyError.kind}: ${journeyError.message}`)
  process.exit(1)
}
process.exit(0)
