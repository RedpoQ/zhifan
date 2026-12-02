import { createRequire } from 'node:module'
import { appendFile, mkdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendPackage = path.resolve(fileURLToPath(new URL('../../../../frontend/package.json', import.meta.url)))
const require = createRequire(frontendPackage)
const { chromium, expect } = require('@playwright/test')

const evidence = process.env.VERIFY_EVIDENCE
const uiUrl = process.env.VERIFY_UI_URL
const apiUrl = process.env.VERIFY_API_URL
const samplePath = process.env.VERIFY_SAMPLE
const expectedVersion = process.env.VERIFY_VERSION
/**
 * `primary` walks the whole material journey and records what the restart has to
 * find again. `restart` runs after `scripts/verify-backend-flow.sh` stopped and
 * started the same backend on the same isolated data root, in a brand new
 * browser session, and only proves the recovery.
 */
const phase = process.env.VERIFY_DRIVE_PHASE ?? 'primary'

if (phase !== 'primary' && phase !== 'restart') {
  throw new Error(`VERIFY_DRIVE_PHASE must be primary or restart, got ${phase}`)
}
const required = {
  VERIFY_EVIDENCE: evidence,
  VERIFY_UI_URL: uiUrl,
  VERIFY_API_URL: apiUrl,
  VERIFY_VERSION: expectedVersion,
  ...(phase === 'primary' ? { VERIFY_SAMPLE: samplePath } : {}),
}
for (const [name, value] of Object.entries(required)) {
  if (!value) throw new Error(`${name} is required`)
}

await mkdir(evidence, { recursive: true })
const actionLog = path.join(evidence, phase === 'primary' ? 'browser-actions.jsonl' : 'browser-actions-restart.jsonl')
await writeFile(actionLog, '')
// The restart phase is a second driver process, so the facts it must find again
// travel through this file instead of through process memory.
const statePath = path.join(evidence, 'drive-state.json')

async function action(page, name, details = {}) {
  const row = { at: new Date().toISOString(), phase, name, url: page.url(), ...details }
  await appendFile(actionLog, `${JSON.stringify(row)}\n`)
}

async function proof(page, name) {
  await page.screenshot({ path: path.join(evidence, `${name}.png`), fullPage: true })
  await writeFile(path.join(evidence, `${name}.aria.txt`), await page.locator('body').ariaSnapshot())
  await action(page, 'proof-captured', { artifact: name })
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/**
 * #216：笔记不再是默认可见的分栏，而是中央工作台的视图 3「坑点笔记」。
 * 驱动按用户路径点进去，并确认正文编辑区在（不只是找到一个同名节点）。
 */
async function openPitfallView(page) {
  await page.getByRole('tab', { name: /坑点笔记/ }).click()
  await expect(page.getByLabel('坑点笔记正文')).toBeVisible()
}

async function threadBundle(page, threadId) {
  const response = await page.request.get(`${apiUrl}/api/study-threads/${encodeURIComponent(threadId)}`)
  if (!response.ok()) throw new Error(`thread bundle read failed: ${response.status()}`)
  return response.json()
}

/** Row count of `study_threads` as the public list API reports it. */
async function threadCount(page) {
  let cursor = null
  let total = 0
  do {
    const query = new URLSearchParams({ limit: '100' })
    if (cursor) query.set('cursor', cursor)
    const response = await page.request.get(`${apiUrl}/api/study-threads?${query.toString()}`)
    if (!response.ok()) throw new Error(`thread list read failed: ${response.status()}`)
    const body = await response.json()
    total += (body.threads ?? []).length
    cursor = body.nextCursor ?? null
  } while (cursor)
  return total
}

function unitRow(page, unitId) {
  return page.locator(`article[data-unit-id="${unitId}"]`)
}

/** The note the thread's draft lives in, as the public bundle reports it. */
async function threadNote(page, threadId) {
  const bundle = await threadBundle(page, threadId)
  const note = bundle?.artifactNoteState?.note ?? null
  if (!note) throw new Error(`thread ${threadId} has no bound note`)
  return note
}

// --- Phase 1: the material journey ---------------------------------------

async function runPrimary(page) {
  await page.goto(`${uiUrl}/upload`, { waitUntil: 'networkidle' })
  await expect(page.getByRole('heading', { name: '资料中心', exact: true })).toBeVisible()
  await expect(page.getByText(`${expectedVersion} 本地版`, { exact: true }).filter({ visible: true }).first()).toBeVisible()
  await expect(page.locator('[data-materials-status="empty"]')).toHaveCount(1)
  await expect(page.getByText('还没有已保存的资料', { exact: true })).toBeVisible()
  await action(page, 'open-upload', { emptyState: true })
  await proof(page, '01-upload-empty')

  // One step: choosing a file imports it. It does NOT create a learning thread
  // any more (#287): the material becomes readable and lands on its learning
  // map, where teaching is organized and studying is started explicitly (#288 P3).
  await page.getByLabel('上传资料文件').setInputFiles(samplePath)
  await page.waitForURL(/\/analysis\/[^/]+$/, { timeout: 45_000 })
  const documentId = decodeURIComponent(new URL(page.url()).pathname.split('/').pop() ?? '')
  if (!documentId) throw new Error('import landed on a URL without a document id')
  await expect(page.getByRole('heading', { name: '资料已可阅读，尚未组织教学', exact: true })).toBeVisible()
  await expect(page.getByText('资料结构（尚未组织教学）').first()).toBeVisible()
  if ((await threadCount(page)) !== 0) throw new Error('importing a document created a study thread')
  await action(page, 'import-lands-on-material-map', { documentId, threads: 0 })
  await proof(page, '02-material-unorganized')

  // Teaching organization is an explicit action too: nothing is written before it.
  await page.locator('[data-unit-list-status="unorganized"]').getByRole('button', { name: '组织教学' }).click()
  await expect(page.locator('[data-unit-list-status="ready"]')).toBeVisible({ timeout: 45_000 })
  const unitsResponse = await page.request.get(`${apiUrl}/api/documents/${encodeURIComponent(documentId)}/learning-units`)
  if (!unitsResponse.ok()) throw new Error(`learning units read failed: ${unitsResponse.status()}`)
  const units = (await unitsResponse.json()).units ?? []
  if (units.length === 0) throw new Error('organizing teaching returned no learning units')
  const unitId = units[0].id
  await action(page, 'teaching-organized', { documentId, unitCount: units.length, unitId })
  await proof(page, '03-teaching-organized')

  // Reading is not a study action: opening the material and walking its chapters
  // must leave `study_threads` untouched.
  for (const unit of units.slice(0, 2)) {
    await unitRow(page, unit.id).getByRole('link', { name: '阅读完整正文' }).click()
    await page.waitForURL(new RegExp(`/read/${documentId}/${unit.id}$`), { timeout: 15_000 })
    // Wait for the reading page itself before asserting its heading: the analysis
    // rows keep their h3 headings until React swaps the route.
    await expect(page.getByRole('navigation', { name: '阅读上下文导航' })).toBeVisible({ timeout: 15_000 })
    await expect(page.getByRole('heading', { level: 2, name: unit.title, exact: true })).toBeVisible()
    await action(page, 'reading-opened', { documentId, unitId: unit.id })
    await page.goto(`${uiUrl}/analysis/${encodeURIComponent(documentId)}`, { waitUntil: 'networkidle' })
    await expect(page.locator('[data-unit-list-status="ready"]')).toBeVisible({ timeout: 15_000 })
  }
  const threadsAfterReading = await threadCount(page)
  if (threadsAfterReading !== 0) throw new Error(`reading created a study thread (${threadsAfterReading})`)
  await action(page, 'reading-creates-no-thread', { documentId, chaptersRead: Math.min(units.length, 2), threads: threadsAfterReading })
  await proof(page, '04-reading-no-thread')

  // The explicit study action: an organized unit enters the shared workbench.
  await unitRow(page, unitId).getByRole('button', { name: '开始学习' }).click()
  await page.waitForURL(/\/threads\/[^/]+$/, { timeout: 45_000 })
  const threadId = new URL(page.url()).pathname.split('/').pop()
  if (!threadId) throw new Error('开始学习 landed on a URL without a thread id')
  await action(page, 'explicit-start-landed', { documentId, unitId, threadId })
  // The URL changes before React swaps the route; wait for the workbench itself.
  await expect(page.getByRole('tab', { name: /坑点笔记/ })).toBeVisible({ timeout: 45_000 })

  const bundle = await threadBundle(page, threadId)
  const source = bundle?.sourceState?.source ?? null
  const boundDocumentId = source?.documentId ?? null
  const boundUnitId = source?.learningUnitId ?? null
  if (boundDocumentId !== documentId || boundUnitId !== unitId) {
    throw new Error(`thread source is not the started unit: ${JSON.stringify(source)}`)
  }
  const title = (bundle?.thread?.title ?? '').trim()
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
  await action(page, 'thread-bound-source', { documentId: boundDocumentId, unitId: boundUnitId, title })
  await proof(page, '05-workbench-from-explicit-start')

  // Repeating the same explicit action reopens that thread; it never creates a second one.
  await page.goto(`${uiUrl}/analysis/${encodeURIComponent(documentId)}`, { waitUntil: 'networkidle' })
  await unitRow(page, unitId).getByRole('button', { name: '开始学习' }).click()
  await page.waitForURL(new RegExp(`/threads/${threadId}$`), { timeout: 45_000 })
  const threadsAfterRepeat = await threadCount(page)
  if (threadsAfterRepeat !== 1) throw new Error(`repeating 开始学习 created ${threadsAfterRepeat} threads`)
  await action(page, 'explicit-start-is-idempotent', { documentId, unitId, threadId, threads: threadsAfterRepeat })
  await proof(page, '06-same-thread-no-duplicate')

  const draftBody = '主动回忆是先自己检索答案，再核对反馈。间隔练习把多次检索分散开，避免只在一次学习中制造熟悉感。'
  await openPitfallView(page)
  await page.getByLabel('坑点笔记正文').fill(draftBody)
  await expect(page.getByTestId('draft-save-status')).toHaveText('已自动保存', { timeout: 15_000 })
  await action(page, 'draft-autosaved', { threadId })
  await proof(page, '07-draft-saved')

  await page.reload({ waitUntil: 'networkidle' })
  await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
  await openPitfallView(page)
  await expect(page.getByLabel('坑点笔记正文')).toHaveValue(draftBody)
  await action(page, 'persistence-after-reload', { threadId, draftRestored: true })
  await proof(page, '08-draft-restored')

  await page.getByRole('button', { name: '打开教练', exact: true }).click()
  await expect(page.getByRole('complementary', { name: 'Agent', exact: true })).toBeVisible()
  await expect(page.getByText('Agent 暂不可用', { exact: true })).toBeVisible()
  const capabilityResponse = await page.request.get(`${apiUrl}/api/agent/capability`)
  const capability = await capabilityResponse.json()
  await writeFile(path.join(evidence, 'agent-capability.json'), `${JSON.stringify(capability, null, 2)}\n`)
  if (!(capability.selectionReady === false || capability.credential_configured === false)) {
    throw new Error(`isolated coach unexpectedly reports a usable provider: ${JSON.stringify(capability)}`)
  }
  await action(page, 'coach-no-provider-boundary', { selectionReady: capability.selectionReady, credentialConfigured: capability.credential_configured, reason: capability.reason })
  await proof(page, '09-coach-no-provider')

  await page.goto(`${uiUrl}/threads`, { waitUntil: 'networkidle' })
  await page.getByRole('link', { name: new RegExp(escapeRegExp(title)) }).first().click()
  await page.waitForURL(new RegExp(`/threads/${threadId}$`))
  await openPitfallView(page)
  await expect(page.getByLabel('坑点笔记正文')).toHaveValue(draftBody)
  await action(page, 'thread-reopened-from-list', { threadId, draftRestored: true })
  await proof(page, '10-thread-reopened')

  // What the restart has to find again: the same thread, the same note, and the
  // same revision. A new revision after the restart would mean the recovery
  // rewrote the draft instead of reading it.
  const note = await threadNote(page, threadId)
  const state = {
    documentId,
    unitId,
    threadId,
    title,
    draftBody,
    noteId: note.id,
    noteRevision: note.revision,
    threads: await threadCount(page),
  }
  await writeFile(statePath, `${JSON.stringify(state, null, 2)}\n`)
  return {
    ...state,
    draftRestored: true,
    coachBoundary: capability.reason,
    explicitStart: true,
    readingCreatesNoThread: true,
    startIdempotent: true,
  }
}

// --- Phase 2: the same isolated data root, after a backend restart --------

async function runRestartRecovery(page) {
  const state = JSON.parse(await readFile(statePath, 'utf8'))

  // The normal entry, not a remembered deep link: the thread list the user sees
  // after reopening the app.
  await page.goto(`${uiUrl}/threads`, { waitUntil: 'networkidle' })
  const listLink = page.getByRole('link', { name: new RegExp(escapeRegExp(state.title)) }).first()
  await expect(listLink).toBeVisible({ timeout: 30_000 })
  await listLink.click()
  await page.waitForURL(new RegExp(`/threads/${state.threadId}$`), { timeout: 30_000 })
  await expect(page.getByRole('heading', { name: state.title, exact: true })).toBeVisible({ timeout: 30_000 })
  const threads = await threadCount(page)
  if (threads !== state.threads) {
    throw new Error(`thread list changed across the restart: ${threads} threads, expected ${state.threads}`)
  }
  await action(page, 'thread-reopened-after-restart', { threadId: state.threadId, threads })
  await proof(page, '11-thread-reopened-after-restart')

  await openPitfallView(page)
  await expect(page.getByLabel('坑点笔记正文')).toHaveValue(state.draftBody, { timeout: 30_000 })
  const note = await threadNote(page, state.threadId)
  if (note.id !== state.noteId) {
    throw new Error(`reopened thread reads a different note: ${note.id} != ${state.noteId}`)
  }
  if (note.bodyMarkdown !== state.draftBody) {
    throw new Error(`draft body after restart does not match what was saved: ${JSON.stringify(note.bodyMarkdown)}`)
  }
  if (note.revision !== state.noteRevision) {
    throw new Error(`the restart wrote a new draft revision: ${note.revision} != ${state.noteRevision}`)
  }
  await action(page, 'draft-restored-after-restart', { threadId: state.threadId, noteId: note.id, revision: note.revision })
  await proof(page, '12-draft-restored-after-restart')

  // The explicit start action must still resolve to the thread created before the
  // restart, with the same source unit and the same draft revision.
  await page.goto(`${uiUrl}/analysis/${encodeURIComponent(state.documentId)}`, { waitUntil: 'networkidle' })
  await expect(page.locator('[data-unit-list-status="ready"]')).toBeVisible({ timeout: 45_000 })
  await unitRow(page, state.unitId).getByRole('button', { name: '开始学习' }).click()
  await page.waitForURL(new RegExp(`/threads/${state.threadId}$`), { timeout: 45_000 })
  await expect(page.getByRole('tab', { name: /坑点笔记/ })).toBeVisible({ timeout: 45_000 })
  const threadsAfterStart = await threadCount(page)
  if (threadsAfterStart !== state.threads) {
    throw new Error(`开始学习 after the restart created a thread: ${threadsAfterStart} threads, expected ${state.threads}`)
  }
  const reopened = await threadBundle(page, state.threadId)
  const source = reopened?.sourceState?.source ?? null
  if (source?.documentId !== state.documentId || source?.learningUnitId !== state.unitId) {
    throw new Error(`reopened thread lost its source unit: ${JSON.stringify(source)}`)
  }
  const reopenedNote = reopened?.artifactNoteState?.note ?? null
  if (reopenedNote?.id !== state.noteId || reopenedNote?.revision !== state.noteRevision) {
    throw new Error(`开始学习 after the restart moved the draft: ${JSON.stringify({ note: reopenedNote?.id, revision: reopenedNote?.revision })}`)
  }
  await openPitfallView(page)
  await expect(page.getByLabel('坑点笔记正文')).toHaveValue(state.draftBody)
  await action(page, 'same-thread-after-restart', {
    threadId: state.threadId,
    documentId: state.documentId,
    unitId: state.unitId,
    threads: threadsAfterStart,
    noteRevision: reopenedNote.revision,
  })
  await proof(page, '13-same-thread-after-restart')

  return {
    threadId: state.threadId,
    documentId: state.documentId,
    unitId: state.unitId,
    noteId: state.noteId,
    noteRevision: state.noteRevision,
    draftRestored: true,
    threadListUnchanged: true,
    startStillIdempotent: true,
  }
}

// --- Driver --------------------------------------------------------------

const browser = await chromium.launch({ headless: true })
// Every driver process gets its own context, so the restart phase starts with
// empty localStorage and no page memory.
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
const page = await context.newPage()
const pageErrors = []
const consoleErrors = []
const apiFailures = []
page.on('pageerror', (error) => pageErrors.push(String(error)))
page.on('console', (message) => {
  if (message.type() === 'error') consoleErrors.push(message.text())
})
page.on('response', (response) => {
  if (response.url().startsWith(apiUrl) && response.status() >= 500) {
    apiFailures.push({ url: response.url(), status: response.status() })
  }
})

const resultPath = path.join(evidence, phase === 'primary' ? 'browser-result.json' : 'browser-result-restart.json')

try {
  const result = phase === 'primary' ? await runPrimary(page) : await runRestartRecovery(page)
  if (pageErrors.length || apiFailures.length) {
    throw new Error(`browser/API errors: ${JSON.stringify({ pageErrors, apiFailures })}`)
  }
  await writeFile(resultPath, `${JSON.stringify({ result: 'PASS', phase, ...result, pageErrors, apiFailures }, null, 2)}\n`)
  await writeFile(path.join(evidence, 'browser-console.json'), `${JSON.stringify({ pageErrors, consoleErrors, apiFailures }, null, 2)}\n`)
  console.log(JSON.stringify({ result: 'PASS', phase, threadId: result.threadId, evidence }))
} catch (error) {
  await proof(page, phase === 'primary' ? '99-failure' : '99-restart-failure').catch(() => {})
  await writeFile(path.join(evidence, 'browser-console.json'), `${JSON.stringify({ pageErrors, consoleErrors, apiFailures }, null, 2)}\n`)
  throw error
} finally {
  await context.close()
  await browser.close()
}
