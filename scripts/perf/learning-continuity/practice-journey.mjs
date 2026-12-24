// Drive the real practice-pack journey and record what the learner waited for (#1244).
//
// One journey per run, on a real Chromium against an isolated backend:
//
//   open the thread's 2. 巩固测验 view
//   press 生成本节练习 (or 换一组练习 when an old pack is seeded)  <- activation
//   wait for the read-only preview (if the reply streams one), then the formal
//   pack's own answer controls, make a real selection, submit, and read the
//   formal record back through the API.
//
// The probe collects facts per animation frame; `practice-replay.mjs` judges
// them. The driver only presses controls a learner presses and reads the page's
// own DOM; the only API writes it expects are the practice-pack session, cancel
// and submit requests.
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { mkdir, writeFile } from 'node:fs/promises'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { parseArgs } from 'node:util'

import { probeSource } from './probe.mjs'
import { buildPracticeReport } from './practice-replay.mjs'

const { values } = parseArgs({
  options: {
    url: { type: 'string' },
    'thread-id': { type: 'string' },
    out: { type: 'string' },
    label: { type: 'string', default: 'practice-journey' },
    scenario: { type: 'string', default: 'success' },
    'timeout-ms': { type: 'string', default: '30000' },
    'press-delay-ms': { type: 'string', default: '300' },
    'select-keys': { type: 'string', default: 'A,B' },
    'plan-file': { type: 'string' },
    'old-pack-id': { type: 'string' },
    'pre-existing-pack': { type: 'boolean', default: false },
    'cancel-after-preview': { type: 'boolean', default: false },
    'skip-submit': { type: 'boolean', default: false },
    'expect-hint-used': { type: 'boolean', default: false },
  },
})

const origin = values.url?.replace(/\/+$/, '')
const threadId = values['thread-id']
const outDir = values.out
const label = values.label
const scenario = values.scenario
const timeoutMs = Number(values['timeout-ms'])
const pressDelayMs = Number(values['press-delay-ms'])
const selectKeys = (values['select-keys'] ?? '')
  .split(',')
  .map((item) => item.trim())
  .filter(Boolean)
const oldPackId = values['old-pack-id'] || null
const preExistingPack = values['pre-existing-pack'] === true
const cancelAfterPreview = values['cancel-after-preview'] === true
const skipSubmit = values['skip-submit'] === true
const expectHintUsed = values['expect-hint-used'] === true

let forbiddenTexts = []
if (values['plan-file']) {
  try {
    const plan = JSON.parse(readFileSync(values['plan-file'], 'utf8'))
    forbiddenTexts = [
      ...(plan.valid?.forbiddenTexts ?? []),
      ...(plan.refused?.forbiddenTexts ?? []),
    ]
  } catch (error) {
    console.error(`BLOCKED: cannot read plan file: ${String(error?.message ?? error)}`)
    process.exit(2)
  }
}

if (!origin || !threadId || !outDir) {
  console.error(
    'USAGE: practice-journey.mjs --url <origin> --thread-id <id> --out <dir> [--scenario <name>]',
  )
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
await mkdir(outDir, { recursive: true })
const browser = await chromium.launch({
  executablePath,
  args: ['--force-prefers-reduced-motion'],
})

const pageErrors = []
const networkErrors = []
const httpErrors = []
const modelUnavailableHttp = []
const explainerCacheMissHttp = []
const apiRequests = []
const externalRequests = []
let snapshot = null
let deadlineMs = null
let journeyError = null
let packBefore = null
let preSubmit = null
let packAfter = null
let readback = null
let session = null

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
    const url = new URL(response.url())
    const asksForModel = url.searchParams.get('checkModel') === 'true'
    if (status === 503 && asksForModel) {
      modelUnavailableHttp.push({ path: url.pathname, status })
      return
    }
    // With the controlled model seam reported ready, the bootstrap explainer
    // cache read answers its normal "no explanation cached yet" 404. That is a
    // read miss the page turns into model-available, not a broken request.
    if (status === 404 && url.pathname === '/api/artifacts/explainers' && asksForModel) {
      explainerCacheMissHttp.push({ path: url.pathname, status })
      return
    }
    httpErrors.push({ url: response.url(), status })
  })

  await page.addInitScript({ content: probeSource() })

  const apiGet = async (path) => {
    const response = await fetch(`${origin}${path}`)
    let body = null
    try {
      body = await response.json()
    } catch {
      body = null
    }
    return { status: response.status, body }
  }
  const packSummary = (body) => {
    if (!body) return null
    const pack = body.pack ?? null
    return {
      status: body.status ?? null,
      reason: body.reason ?? null,
      packId: pack?.packId ?? null,
      unitId: body.unitId ?? null,
      seeded: pack
        ? pack.items.map((item) => ({
            itemId: item.itemId,
            questionId: item.questionId,
            kind: item.kind,
            optionKeys: (item.options ?? []).map((option) => option.key),
          }))
        : [],
      submissionsCount: Object.keys(body.submissions ?? {}).length,
    }
  }
  const readPack = async () => {
    const response = await apiGet(
      `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack`,
    )
    return response.body
  }
  const waitFor = async (predicate, timeout = timeoutMs, polling = 50) => {
    const endAt = Date.now() + timeout
    while (Date.now() < endAt) {
      if (await predicate()) return true
      await page.waitForTimeout(polling)
    }
    return false
  }

  await page.goto(`${origin}/threads/${encodeURIComponent(threadId)}`, {
    waitUntil: 'domcontentloaded',
  })
  await page.waitForSelector('h1[data-thread-revision]', { timeout: timeoutMs })
  await page.waitForSelector('[data-testid="workbench-view-body"]', { timeout: timeoutMs })
  await page.locator('[data-testid="workbench-view-quiz"]').click({ timeout: timeoutMs })
  await page.waitForSelector('[data-testid="practice-pack-pane"]', { timeout: timeoutMs })

  if (preExistingPack) {
    await page.waitForSelector('[data-testid="practice-pack-body"]', { timeout: timeoutMs })
    await page.waitForSelector('[data-testid="practice-active-item"]', { timeout: timeoutMs })
    packBefore = packSummary(await readPack())
    await writeFile(join(outDir, 'pack-before.json'), JSON.stringify(packBefore ?? {}, null, 2) + '\n')
  }

  await waitFor(async () => {
    const ready = await page.evaluate(() => {
      const buttons = Array.from(document.querySelectorAll('button'))
      const generate = buttons.find((button) =>
        /生成本节练习|换一组练习/.test(String(button.textContent || '')),
      )
      const blocked = document.querySelector(
        '[data-testid="practice-model-blocked"], [data-testid="practice-failure"]',
      )
      return Boolean(generate || blocked)
    })
    return ready
  }, Math.min(timeoutMs, 15000))

  let activationClicked = false
  const generateName = preExistingPack ? /换一组练习/ : /生成本节练习/
  const generateLocator = page.getByRole('button', { name: generateName }).first()
  let generateVisible = false
  const blockedVisible = await page
    .locator('[data-testid="practice-model-blocked"], [data-testid="practice-failure"]')
    .count()
  if (!blockedVisible) {
    try {
      await generateLocator.waitFor({ state: 'visible', timeout: 5000 })
      generateVisible = true
    } catch {
      generateVisible = false
    }
  }
  if (generateVisible) {
    if (pressDelayMs > 0) await page.waitForTimeout(pressDelayMs)
    await generateLocator.click({ timeout: timeoutMs })
    activationClicked = true
  } else if (!blockedVisible) {
    journeyError = {
      kind: 'generate-control-unavailable',
      message: '生成本节练习 control and model block were both absent',
    }
  }

  if (preExistingPack && activationClicked) {
    await waitFor(async () => {
      return page.evaluate(() =>
        Boolean(
          document.querySelector('[data-testid="practice-regenerating"]') ||
            document.querySelector('[data-testid="practice-failure"]'),
        ),
      )
    }, Math.min(timeoutMs, 8000))
  }

  if (cancelAfterPreview && activationClicked) {
    const previewSeen = await waitFor(async () => {
      return page.evaluate(() => Boolean(document.querySelector('[data-testid="practice-first-question"]')))
    }, Math.min(timeoutMs, 12000))
    if (!previewSeen) {
      journeyError = journeyError ?? {
        kind: 'preview-not-observed',
        message: 'preview did not appear before the cancel step',
      }
    }
    const cancelButton = page.locator('[data-testid="practice-cancel-generate"]').first()
    try {
      await cancelButton.waitFor({ state: 'visible', timeout: timeoutMs })
      await cancelButton.click({ timeout: timeoutMs })
    } catch (error) {
      journeyError = journeyError ?? {
        kind: 'cancel-control-unavailable',
        message: String(error?.message ?? error),
      }
    }
    await waitFor(async () => {
      return page.evaluate(() => {
        const generating = document.querySelector(
          '[data-testid="practice-generating"], [data-testid="practice-regenerating"]',
        )
        if (generating) return false
        if (document.querySelector('[data-testid="practice-first-question"]')) return false
        return (
          Boolean(document.querySelector('[data-testid="practice-pack-body"]')) ||
          Boolean(document.querySelector('[data-testid="practice-model-blocked"]')) ||
          Boolean(document.querySelector('[data-testid="practice-failure"]'))
        )
      })
    }, Math.min(timeoutMs, 15000))
  } else if (!skipSubmit && activationClicked) {
    if (scenario === 'old_pack_failure') {
      await waitFor(async () => {
        return page.evaluate(() => Boolean(document.querySelector('[data-testid="practice-failure"]')))
      }, timeoutMs)
    }
    const inputtable = await waitFor(async () => {
      return page.evaluate(() => {
        const item = document.querySelector('[data-testid="practice-active-item"]')
        if (!item) return false
        const textarea = item.querySelector('textarea[data-testid^="practice-answer-text-"]')
        if (textarea) return !textarea.readOnly && !textarea.disabled
        const buttons = Array.from(item.querySelectorAll('button'))
        return buttons.some(
          (button) =>
            !button.hasAttribute('disabled') &&
            (button.querySelector('[data-testid^="mc-checkbox-"]') ||
              button.querySelector('[data-testid^="sc-radio-"]')),
        )
      })
    }, timeoutMs)
    if (!inputtable) {
      journeyError = journeyError ?? {
        kind: 'formal-question-not-inputtable',
        message: 'formal practice question never became inputtable',
      }
    } else {
      try {
        const activeItem = page.locator('[data-testid="practice-active-item"]').first()
        const textareaLocator = activeItem.locator('textarea[data-testid^="practice-answer-text-"]')
        if ((await textareaLocator.count()) > 0) {
          await textareaLocator.first().click({ timeout: timeoutMs })
          await page.keyboard.type('比较中点后保留可能包含目标的一半区间', { delay: 5 })
        } else {
          for (const key of selectKeys) {
            const option = activeItem
              .locator('button')
              .filter({
                has: page.locator(
                  `[data-testid="mc-checkbox-${key}"], [data-testid="sc-radio-${key}"]`,
                ),
              })
              .first()
            if ((await option.count()) === 0) continue
            await option.click({ timeout: timeoutMs })
          }
        }
        const submitEnabled = await waitFor(async () => {
          return page.evaluate(() => {
            const item = document.querySelector('[data-testid="practice-active-item"]')
            if (!item) return false
            const submit = Array.from(item.querySelectorAll('button')).find((button) =>
              /提交答案/.test(String(button.textContent || '')),
            )
            return Boolean(
              submit &&
                !submit.hasAttribute('disabled') &&
                submit.getAttribute('aria-disabled') !== 'true',
            )
          })
        }, Math.min(timeoutMs, 10000))
        if (submitEnabled) {
          const preBody = await readPack()
          const preAtMs = await page.evaluate(() => performance.now())
          preSubmit = { ...packSummary(preBody), atMs: preAtMs }
          await writeFile(
            join(outDir, 'pack-pre-submit.json'),
            JSON.stringify({ summary: preSubmit, raw: preBody }, null, 2) + '\n',
          )
          const submit = activeItem
            .locator('button')
            .filter({ hasText: /提交答案/ })
            .first()
          await submit.click({ timeout: timeoutMs })
          const receiptSeen = await waitFor(async () => {
            return page.evaluate(() =>
              Boolean(document.querySelector('[data-testid="practice-verdict-banner"]')),
            )
          }, timeoutMs)
          if (!receiptSeen) {
            journeyError = journeyError ?? {
              kind: 'receipt-not-observed',
              message: 'verdict banner did not appear after submit',
            }
          } else {
            const afterBody = await readPack()
            const readbackAtMs = await page.evaluate(() => performance.now())
            packAfter = packSummary(afterBody)
            const item = afterBody?.pack?.items?.[0] ?? null
            const submissions = afterBody?.submissions ?? {}
            const keys = Object.keys(submissions)
            const submission = item ? submissions[item.itemId] ?? null : null
            const selected = submission
              ? Array.isArray(submission.selectedKeys)
                ? submission.selectedKeys
                : submission.selectedKey
                  ? [submission.selectedKey]
                  : []
              : []
            const expectedKeys = [...selectKeys].sort()
            const selectedMatches =
              selected.length === expectedKeys.length &&
              [...selected].sort().every((key, index) => key === expectedKeys[index])
            const deliveredKeys = (item?.options ?? []).map((option) => option.key)
            const identityMatches = Boolean(
              item &&
                submission &&
                submission.itemId === item.itemId &&
                submission.questionId === item.questionId &&
                selectedMatches &&
                expectedKeys.every((key) => deliveredKeys.includes(key)),
            )
            const assistanceMatches = submission
              ? submission.hintUsed === expectHintUsed
              : false
            const uniqueFormalRecord = Boolean(
              submission &&
                keys.length === 1 &&
                keys[0] === item?.itemId,
            )
            const actualPackId = afterBody?.pack?.packId ?? null
            const expectedPackId = oldPackId ?? null
            const packMatchesExpected = expectedPackId ? actualPackId === expectedPackId : true
            const preSubmitMatches = Boolean(
              preSubmit &&
                preSubmit.packId === actualPackId &&
                preSubmit.submissionsCount === 0,
            )
            const verified =
              identityMatches &&
              assistanceMatches &&
              uniqueFormalRecord &&
              packMatchesExpected &&
              preSubmitMatches
            readback = {
              atMs: readbackAtMs,
              source: 'GET /api/study-threads/{id}/practice-pack after receipt',
              status: 200,
              packId: actualPackId,
              itemId: item?.itemId ?? null,
              questionId: item?.questionId ?? null,
              submissionsCount: keys.length,
              selectedKeys: selected,
              expectedSelectKeys: expectedKeys,
              hintUsed: submission?.hintUsed ?? null,
              expectHintUsed,
              uniqueFormalRecord,
              identityMatches,
              assistanceMatches,
              packMatchesExpected,
              expectedPackId,
              preSubmitMatches,
              verified,
              submission: submission
                ? {
                    status: submission.status ?? null,
                    itemId: submission.itemId,
                    questionId: submission.questionId,
                    result: submission.result ?? null,
                    judged: submission.judged ?? null,
                    selectedKeys: selected,
                    hintUsed: submission.hintUsed ?? null,
                    wrongOrHint: submission.wrongOrHint ?? null,
                    review: submission.review ?? null,
                  }
                : null,
            }
            await writeFile(
              join(outDir, 'pack-after.json'),
              JSON.stringify({ summary: packAfter, raw: afterBody }, null, 2) + '\n',
            )
          }
        } else {
          journeyError = journeyError ?? {
            kind: 'submit-not-enabled',
            message: '提交答案 never became enabled after the real selection',
          }
        }
      } catch (error) {
        journeyError = journeyError ?? {
          kind: 'submit-step-failed',
          message: String(error?.message ?? error),
        }
      }
    }
  } else if (skipSubmit && activationClicked) {
    await waitFor(async () => {
      return page.evaluate(() => {
        if (document.querySelector('[data-testid="practice-failure"]')) return true
        if (document.querySelector('[data-testid="practice-model-blocked"]')) return true
        return false
      })
    }, Math.min(timeoutMs, 15000))
    await page.waitForTimeout(120)
  } else {
    await page.waitForTimeout(300)
  }

  if (!packAfter && preExistingPack) {
    packAfter = packSummary(await readPack())
  }
  const sessionResponse = await apiGet(
    `/api/study-threads/${encodeURIComponent(threadId)}/practice-pack/sessions`,
  )
  session = sessionResponse.body ?? null
  if (packBefore) {
    await writeFile(join(outDir, 'pack-before.json'), JSON.stringify(packBefore, null, 2) + '\n')
  }

  deadlineMs = await page.evaluate(() => performance.now())
  snapshot = await page.evaluate(() => {
    window.__zhifanLearningContinuityStop()
    return window.__zhifanLearningContinuitySnapshot()
  })
  snapshot.meta = {
    entryUrl: page.url(),
    apiRequests,
    externalRequests,
    readback,
    session,
    packBefore,
    preSubmit,
    packAfter,
    activationClicked,
    generateVisible,
  }
} catch (error) {
  journeyError = journeyError ?? {
    kind: 'driver-error',
    message: String(error?.message ?? error),
  }
} finally {
  await browser.close()
}

const report = buildPracticeReport({
  snapshot: snapshot ?? { installedAt: 0, frames: [], activations: [] },
  forbiddenTexts,
  preExistingPack,
  deadlineMs,
  pageErrors,
  networkErrors,
  httpErrors,
  journeyError,
})
report.diagnostics.modelUnavailableHttp = modelUnavailableHttp
report.diagnostics.explainerCacheMissHttp = explainerCacheMissHttp
report.diagnostics.journeyError = journeyError
report.diagnostics.scenario = scenario
report.diagnostics.packBefore = packBefore
report.diagnostics.packAfter = packAfter
report.diagnostics.modelCalls = null

const meta = {
  label,
  scenario,
  head: process.env.HEAD_SHA ?? null,
  head_tree: process.env.HEAD_TREE ?? null,
  chromium: browser.version(),
  executablePath: executablePath ?? 'playwright-default',
  node: process.version,
  origin,
  threadId,
  viewport: { width: 1440, height: 900 },
  reducedMotion: true,
  timeoutMs,
  pressDelayMs,
  selectKeys,
  expectHintUsed,
  preExistingPack,
  cancelAfterPreview,
  skipSubmit,
  oldPackId,
  url: snapshot?.meta?.entryUrl ?? null,
  readback,
  session,
  packBefore,
  preSubmit,
  packAfter,
  apiRequestsCount: apiRequests.length,
  externalRequestsCount: externalRequests.length,
  modelUnavailableHttp: modelUnavailableHttp.length,
  explainerCacheMissHttp: explainerCacheMissHttp.length,
  pageErrors: pageErrors.length,
  networkErrors: networkErrors.length,
  httpErrors: httpErrors.length,
}
await writeFile(join(outDir, 'snapshot.json'), JSON.stringify(snapshot ?? {}, null, 2) + '\n')
await writeFile(join(outDir, 'report.json'), JSON.stringify(report, null, 2) + '\n')
await writeFile(join(outDir, 'meta.json'), JSON.stringify(meta, null, 2) + '\n')

console.log(
  JSON.stringify({
    label,
    scenario,
    outcome: report.outcome,
    terminal: report.terminal,
    stages: Object.fromEntries(
      Object.entries(report.stages).map(([name, stage]) => [name, stage.sinceActivationMs]),
    ),
    missingStages: report.missingStages,
    taskBlockedMs: report.account?.task.totalMs ?? null,
    workbenchBlockedMs: report.account?.workbench.totalMs ?? null,
    previewPrompts: report.practice.previewPrompts,
    readbackVerified: report.diagnostics.readbackVerified,
    answerLeaks: report.practice.answerLeaksBeforeReceipt.length,
    apiWrites: report.diagnostics.apiWrites.length,
    unexpectedApiWrites: report.diagnostics.unexpectedApiWrites.length,
    externalRequests: externalRequests.length,
    explainerCacheMissHttp: explainerCacheMissHttp.length,
    pageErrors: pageErrors.length,
    networkErrors: networkErrors.length,
    httpErrors: httpErrors.length,
  }),
)

if (!snapshot) process.exit(1)
if (pageErrors.length > 0) process.exit(1)
process.exit(0)
