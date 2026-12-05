/**
 * F-D01 资料旅程（桌面）：导入资料 → 组织教学 → 开始学习 → 写坑点笔记 → 重启恢复。
 *
 * Provider-free on purpose. Every step is a user action in the real Tauri window;
 * the facts it asserts come from the screen, the app's own IPC transport and a
 * read-only open of the run's SQLite file.
 */

import {
  CheckFailure,
  clickByLabel,
  clickByText,
  fillField,
  makeChecker,
  restartApp,
  seesText,
  textOf,
  waitForSelector,
  waitForText,
  waitForUrl,
} from '../lib/act.mjs'
import { createAppSession, copyDiagnostics, repoDataFingerprint } from '../lib/run.mjs'
import { apiGet } from '../lib/w3c.mjs'

export const meta = {
  id: 'material-journey',
  title: '资料旅程：导入 → 组织教学 → 开始学习 → 坑点笔记 → 重启恢复',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none (isolated data root, no provider row, no key in env)',
}

export default async function run(context) {
  const { state, runDir, evidence, samplePath } = context
  let { session } = context
  const { check, results } = makeChecker(evidence)
  const page = (fragment) => waitForUrl(session, fragment)
  const note = '第一条坑点：先写判据，再做卡片。判据写不清楚的内容先放回资料里读完再拆。'

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)
  const countsBefore = await evidence.counts('before')

  // ---------------------------------------------------------------- 1. 今日学习台
  const homeUrl = await session.getUrl()
  check('app-url-is-tauri', homeUrl.startsWith('tauri://localhost'), `url=${homeUrl}`)
  await waitForText(session, '今日学习台')
  await evidence.proof(session, 'today-desk')
  check('starts-empty', countsBefore.study_threads === 0, `study_threads=${countsBefore.study_threads}`)

  // ---------------------------------------------------------------- 2. 导入资料
  await uploadFileThroughInput(session, samplePath)
  const analysisUrl = await page('/analysis/')
  const documentId = analysisUrl.split('/analysis/')[1].split(/[?#]/)[0]
  check('upload-created-document', Boolean(documentId), `documentId=${documentId}`)
  await waitForText(session, '资料已可阅读，尚未组织教学')
  await evidence.proof(session, 'material-imported-unorganized', { documentId })

  const documents = await apiGet(session, '/api/documents')
  check('one-document-in-api', documents.json.total === 1, `total=${documents.json.total}`)
  await evidence.writeJson('api-documents.json', documents.json)

  const countsAfterImport = await evidence.counts('after-import')
  check(
    'import-does-not-teach',
    countsAfterImport.study_threads === 0 && countsAfterImport.learning_units === 0,
    `study_threads=${countsAfterImport.study_threads} learning_units=${countsAfterImport.learning_units}`,
  )

  // ---------------------------------------------------------------- 3. 组织教学
  await clickByText(session, '组织教学', { selector: '[data-unit-list-status="unorganized"] button' })
  await waitForSelector(session, '[data-unit-list-status="ready"]', { timeoutMs: 40000 })
  await evidence.proof(session, 'units-organized', { documentId })

  const units = await apiGet(session, `/api/documents/${documentId}/learning-units`)
  const firstUnit = units.json.units[0]
  check('units-exist', Boolean(firstUnit?.id), `units=${units.json.units.length}`)
  await evidence.writeJson('api-learning-units.json', units.json)

  const countsOrganized = await evidence.counts('organized')
  check(
    'organize-writes-units',
    countsOrganized.learning_units > 0 && countsOrganized.study_threads === 0,
    `learning_units=${countsOrganized.learning_units} study_threads=${countsOrganized.study_threads}`,
  )

  // ---------------------------------------------------------------- 4. 阅读不是学习动作
  await clickByText(session, '阅读完整正文', { selector: 'a', exact: true })
  await page('/read/')
  await waitForText(session, firstUnit.title)
  await evidence.proof(session, 'reading-page')
  const countsReading = await evidence.counts('after-reading')
  check(
    'reading-creates-no-thread',
    countsReading.study_threads === 0,
    `study_threads=${countsReading.study_threads} after opening the reading page`,
  )
  await session.back()
  await page('/analysis/')
  await waitForSelector(session, '[data-unit-list-status="ready"]')

  // ---------------------------------------------------------------- 5. 开始学习
  await clickByText(session, '开始学习')
  const threadUrl = await page('/threads/')
  const threadId = threadUrl.split('/threads/')[1].split(/[?#]/)[0]
  await waitForSelector(session, `[data-testid="workbench-view-model"]`)
  await evidence.proof(session, 'thread-opened', { threadId })

  const bundle = await apiGet(session, `/api/study-threads/${threadId}`)
  await evidence.writeJson('api-thread.json', bundle.json)
  check(
    'thread-bound-to-unit',
    bundle.json.thread.sourceRef?.documentId === documentId &&
      bundle.json.thread.sourceRef?.learningUnitId === firstUnit.id,
    `sourceRef=${JSON.stringify(bundle.json.thread.sourceRef)}`,
  )
  const heading = await session.findElement('h1')
  const headingText = await textOf(session, heading)
  check('thread-title-on-screen', headingText.includes(bundle.json.thread.title), `h1=${JSON.stringify(headingText)}`)

  // ---------------------------------------------------------------- 6. 显式动作幂等
  await session.back()
  await page('/analysis/')
  await waitForSelector(session, '[data-unit-list-status="ready"]')
  await clickByText(session, '开始学习')
  const secondUrl = await page('/threads/')
  check('start-study-is-idempotent', secondUrl.includes(threadId), `first=${threadId} second=${secondUrl}`)
  const countsAfterSecondStart = await evidence.counts('after-second-start')
  check(
    'second-start-creates-no-thread',
    countsAfterSecondStart.study_threads === 1,
    `study_threads=${countsAfterSecondStart.study_threads}`,
  )

  // ---------------------------------------------------------------- 7. 坑点笔记自动保存
  await openPitfallView(session)
  await fillField(session, '[aria-label="坑点笔记正文"]', note)
  await waitForText(session, '已自动保存', { timeoutMs: 20000 })
  await evidence.proof(session, 'pitfall-note-saved', { threadId })

  const revisions = await evidence.db(
    'note-revisions',
    'SELECT note_id, revision, body_markdown FROM note_revisions ORDER BY revision',
  )
  check(
    'note-written-to-server',
    revisions.length > 0 && revisions.at(-1).body_markdown.includes('先写判据'),
    `revisions=${revisions.length} body=${JSON.stringify(revisions.at(-1)?.body_markdown?.slice(0, 40))}`,
  )

  // ---------------------------------------------------------------- 8. 无 Provider 边界
  await clickByLabel(session, '打开教练')
  await waitForText(session, 'Agent 暂不可用', { timeoutMs: 20000 })
  await evidence.proof(session, 'coach-unavailable')
  const countsWithCoach = await evidence.counts('coach-open')
  check(
    'no-model-call-without-provider',
    countsWithCoach.provider_calls === 0,
    `provider_calls=${countsWithCoach.provider_calls}`,
  )

  // ---------------------------------------------------------------- 9. 重启恢复
  const restarted = await restartApp({
    session,
    port: state.port,
    runDir,
    createAppSession,
  })
  session = restarted.session
  context.session = session
  await evidence.proof(session, 'after-restart-home')
  check(
    'restart-kept-thread',
    (await apiGet(session, `/api/study-threads/${threadId}`)).json.thread.id === threadId,
    `thread ${threadId} readable after restart`,
  )

  // Resume through the entry a user would use: the today desk's continue card.
  await waitForSelector(session, '[data-testid="today-continue-list"]', { label: 'continue card list' })
  const resumedUrl = await openThreadFromCard(session, threadId)
  check('continue-card-reopens-thread', resumedUrl.includes(threadId), `url=${resumedUrl}`)
  await evidence.proof(session, 'thread-reopened-from-continue-card', { threadId })

  // And through the full list: 全部记录 → /threads → the same thread.
  // #460 把文案从「全部记录」改成「全部记录 →」，所以这里按包含匹配；精确匹配会让
  // nightly 在 material 这一步就死掉，根本走不到后面的场景。
  await session.back()
  await page('/')
  const listUrl = await clickByText(session, '全部记录', { selector: 'a', exact: false }).then(() => page('/threads'))
  await waitForText(session, '进行中的学习线程')
  await evidence.proof(session, 'threads-list-after-restart')
  const reopened = await openThreadFromList(session, threadId)
  check('threads-list-reopens-thread', reopened.includes(threadId), `url=${reopened} (list ${listUrl})`)

  await openPitfallView(session)
  const restored = await readEditorText(session, '[aria-label="坑点笔记正文"]')
  check('note-restored-after-restart', restored.includes('先写判据'), `editor=${JSON.stringify(restored.slice(0, 60))}`)
  await evidence.proof(session, 'note-restored-after-restart', { threadId })

  // ---------------------------------------------------------------- 10. 隔离与收尾
  const repoDataAfter = await repoDataFingerprint()
  await evidence.writeJson('repo-data-after.json', repoDataAfter)
  check(
    'repo-data-untouched',
    repoDataAfter.digest === repoDataBefore.digest,
    `before=${repoDataBefore.digest.slice(0, 12)} after=${repoDataAfter.digest.slice(0, 12)} files=${repoDataAfter.files}`,
  )

  const countsAfter = await evidence.counts('after')
  check(
    'no-provider-calls-in-run',
    countsAfter.provider_calls === 0,
    `provider_calls=${countsAfter.provider_calls}`,
  )
  await copyDiagnostics(runDir, evidence.dir)
  await evidence.writeJson('checks.json', results)

  return {
    notes: [
      `documentId=${documentId}`,
      `threadId=${threadId}`,
      `unit=${firstUnit.title}`,
      `proofs=${evidence.proofs.length}`,
      'model: none (no provider row, no key in the isolated environment)',
    ],
    facts: { documentId, threadId, firstUnit: firstUnit.id },
  }
}

async function uploadFileThroughInput(session, filePath) {
  // The quick-start card owns the only real file input on this screen.
  const input = await session.findElement('input[type="file"]')
  await session.sendKeys(input, filePath)
}

/** View 3「坑点笔记」: the tab carries a stable data-testid, its label carries a status word. */
async function openPitfallView(session) {
  const tab = await waitForSelector(session, '[data-testid="workbench-view-pitfall"]')
  await session.click(tab)
  await waitForSelector(session, '[aria-label="坑点笔记正文"]', { label: 'pitfall editor' })
}

/**
 * Both resume entries render `<Link to={studyThreadPath(id)}>`, so the href is the
 * stable handle. Matching on the visible title would race the list's fetch and
 * would fail on a title that the list truncates.
 */
async function openThreadFromCard(session, threadId) {
  const link = await waitForSelector(session, `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`, {
    label: 'continue card entry',
  })
  await session.click(link)
  return waitForUrl(session, `/threads/${threadId}`)
}

async function openThreadFromList(session, threadId) {
  const link = await waitForSelector(session, `a[href="/threads/${threadId}"]`, { label: 'thread list entry' })
  await session.click(link)
  return waitForUrl(session, `/threads/${threadId}`)
}

async function readEditorText(session, css) {
  const element = await session.findElement(css)
  return session.property(element, 'value')
}
