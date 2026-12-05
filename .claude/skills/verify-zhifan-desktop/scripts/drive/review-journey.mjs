/**
 * F-D05 复习会话与到期复查（桌面）：
 * 今日学习台空队列 → 自由探索能力目标答错经真实路径生成 FSRS 到期卡（Again ~3.3s） →
 * 线程内显式设置复查排期（明天复查 → 3 天后复查）并核对服务端 schedule →
 * 今日学习台点击到期卡进入 `/review/due/:cardId` → 读题作答 → 反馈 → 返回首页到期卡队列清空 →
 * 学习地图单元「为这个单元开始复习」→ 工作区 review 标签 prepared 即 active →
 * 保存一条回答并按 API 与库回读 → 结束这一轮，结束时回答仍可见 →
 * 重启后重读 `review/today`、`schedule` 与这次复习会话一致（provider_calls=0、review_tasks=0）。
 */

import {
  clickByText,
  fieldValue,
  fillField,
  makeChecker,
  restartApp,
  textOf,
  uploadFile,
  waitForSelector,
  waitForText,
  waitForUrl,
} from '../lib/act.mjs'
import { createAppSession, copyDiagnostics, repoDataFingerprint } from '../lib/run.mjs'
import { apiGet, waitFor } from '../lib/w3c.mjs'

/**
 * Wait for a terminal *state*, telling empty, still-loading and error apart.
 *
 * A copy-based wait breaks whenever the wording changes, and it cannot say which
 * of the three states the app was actually in when the wait expired. The page
 * marks each state with its own testid for exactly this reason.
 *
 * `loading`、`pending` 都是还没收敛的中间态（刚切回页面、请求还在飞），继续等到
 * deadline；只有 `error` 是终态，立刻失败。以前把 `loading` 当终态，刚从复查页退回
 * 首页就会立即失败（本地 nightly 复现：app is in "loading"）。
 *
 * 状态探测按 `-empty` 前缀限定到同一栏，以免把另一栏的 loading/error 当成本栏的。
 *
 * The session speaks the W3C verb `executeSync` (POST /execute/sync); it has no
 * `evaluate`. Passing a function here left the poll throwing `session.evaluate
 * is not a function` on the first tick, which is what failed the nightly run.
 */
async function waitEmptyState(session, testId, label, { timeoutMs = 15000 } = {}) {
  const prefix = testId.replace(/-empty$/, '')
  const deadline = Date.now() + timeoutMs
  let last = 'nothing observed'
  while (Date.now() < deadline) {
    const state = await session
      .executeSync(
        `const emptyId = String(arguments[0])
         const prefix = String(arguments[1])
         if (document.querySelector('[data-testid="' + emptyId + '"]')) return 'empty'
         if (document.querySelector('[data-testid="' + prefix + '-loading"]')) return 'loading'
         if (document.querySelector('[data-testid="' + prefix + '-error"]')) return 'error'
         return 'pending'`,
        [testId, prefix],
      )
      .catch(() => 'unreachable')
    last = state
    if (state === 'empty') return
    if (state === 'error') {
      throw new Error(`${label}: expected the empty state, app is in "${state}"`)
    }
    await new Promise((resolve) => setTimeout(resolve, 100))
  }
  throw new Error(`${label}: no empty state after ${timeoutMs}ms (last observed: ${last})`)
}

export const meta = {
  id: 'review-journey',
  title: '复习会话：真实路径造到期卡 → 到期复查作答反馈 → 学习地图单元复习会话开始/作答/结束 → 重启一致',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none (isolated data root, no provider row, no key in env)',
}

const PRECISE_ANSWER = '三个必要条件：定义域、对应法则、值域。'
const WRONG_ANSWER = '这是与冻结判据无关的错误回答。'

export default async function run(context) {
  const { state, runDir, evidence, samplePath } = context
  let { session } = context
  const { check, results } = makeChecker(evidence)

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)
  const countsBefore = await evidence.counts('before')

  // ---------------------------------------------------------------- 1. 今日学习台初始空复查队列
  const homeUrl = await session.getUrl()
  check('app-url-is-tauri', homeUrl.startsWith('tauri://localhost'), `url=${homeUrl}`)
  await waitForText(session, '今日学习台')
  // Wait on the state marker, never on copy. The previous version waited for
  // 「今天暂时没有到期卡」, which is the *due-card* empty text, so this step timed
  // out for 15 s and the journey died on its first assertion
  // (nightly review 20261204-095518). The review card has its own empty state.
  await waitForSelector(session, '[data-testid="today-review-card"]')
  await waitEmptyState(session, 'today-review-empty', 'initial empty review card')
  check('starts-with-no-review-tasks', countsBefore.review_tasks === 0, `review_tasks=${countsBefore.review_tasks}`)

  // ---------------------------------------------------------------- 2. 真实路径造到期卡：能力目标答错
  await fillField(session, '#today-topic-input', '函数定义的三个必要条件')
  await clickByText(session, '开始学习', { selector: '[data-testid="today-quick-start"] button' })
  await waitForUrl(session, '/threads/')
  const threadId = (await session.getUrl()).split('/threads/')[1].split(/[?#]/)[0]

  await session.click(await waitForSelector(session, '[data-testid="workbench-view-quiz"]'))
  await waitForSelector(session, '[data-testid="thread-objective-section"]')

  await fillField(session, '#objective-action', '回忆并写出')
  await fillField(session, '#objective-content', '函数定义的三个必要条件')
  await fillField(session, '#objective-criterion-1', PRECISE_ANSWER)
  await session.click(await waitForSelector(session, '[data-testid="objective-seal"]'))

  const sealedVersionId = await waitFor(async () => {
    const section = await session.findElement('[data-testid="thread-objective-section"]')
    return session.getAttribute(section, 'data-objective-version-id')
  }, { label: 'sealed objective version id' })
  check('objective-sealed', Boolean(sealedVersionId), `version=${sealedVersionId}`)

  await session.click(await waitForSelector(session, '[data-testid="objective-instrument-generate"]'))
  await waitForSelector(session, '[data-testid="objective-instrument-stem"]', { timeoutMs: 30000 })

  await fillField(session, '[data-testid="objective-answer-input"]', WRONG_ANSWER)
  await session.click(await waitForSelector(session, '[data-testid="objective-answer-submit"]'))
  await waitForSelector(session, '[data-testid="objective-answer-receipt"]', { timeoutMs: 30000 })
  await waitForSelector(session, '[data-testid="objective-evidence-record"][data-contribution="counter"]')
  await evidence.proof(session, 'wrong-answer-creates-fsrs-card', { threadId, sealedVersionId })

  const expectedCardId = `release:objective:${sealedVersionId}`
  const cardsAfterWrong = await evidence.db(
    'fsrs-after-wrong',
    'SELECT id, objective_version_id, state, due_at, review_count FROM fsrs_cards',
  )
  const cardBefore = cardsAfterWrong.find((row) => row.id === expectedCardId)
  check(
    'fsrs-card-created-via-wrong-answer',
    Boolean(cardBefore) && cardBefore.review_count === 1,
    `card=${JSON.stringify(cardBefore)}`,
  )

  // ---------------------------------------------------------------- 3. 启动独立检验会话并设置复查排期（明天 → 3 天后）
  await clickByText(session, '手动出题继续', { selector: '[aria-label="独立检验与复查"] button' })
  await fillField(session, '#manual-challenge-prompt', '复查自测：写出函数定义的三个必要条件')
  await clickByText(session, '启动手动演练题', { selector: '[aria-label="独立检验与复查"] button' })
  await waitForText(session, '查看提示（会记入记录）')

  await clickByText(session, '3 天后复查', { selector: '[aria-label="独立检验与复查"] button:not([disabled])' })
  const threeDayDueAt = await waitFor(async () => {
    const sectionText = await textOf(session, await session.findElement('[aria-label="独立检验与复查"]'))
    if (sectionText.includes('复查排期：未排期')) return null
    const enabled = await session.findElements('[aria-label="独立检验与复查"] button:not([disabled])')
    if (enabled.length < 2) return null
    const res = await apiGet(session, `/api/study-threads/${threadId}`)
    return res.json.schedule?.dueAt ?? null
  }, { label: '3-day schedule persisted' })

  await clickByText(session, '明天复查', { selector: '[aria-label="独立检验与复查"] button:not([disabled])' })
  const bundleScheduled = await waitFor(async () => {
    const res = await apiGet(session, `/api/study-threads/${threadId}`)
    const dueAt = res.json.schedule?.dueAt ?? null
    if (!dueAt || dueAt === threeDayDueAt) return null
    return res.json
  }, { label: 'tomorrow schedule projection updated' })
  await evidence.writeJson('api-thread-scheduled.json', bundleScheduled)

  const scheduledDueAt = bundleScheduled.schedule.dueAt
  const reviewSessionId = bundleScheduled.thread.reviewSessionId
  check(
    'thread-schedule-persisted',
    Boolean(scheduledDueAt && reviewSessionId && scheduledDueAt < threeDayDueAt),
    `threeDayDueAt=${threeDayDueAt} tomorrowDueAt=${scheduledDueAt}`,
  )

  const schedulesBefore = await evidence.db(
    'review-schedules-before',
    'SELECT id, session_id, due_at, state FROM review_schedules ORDER BY created_at',
  )
  check(
    'db-schedule-matches-thread',
    schedulesBefore.length >= 2 &&
      schedulesBefore.some((row) => row.session_id === reviewSessionId && row.due_at === scheduledDueAt),
    `schedules=${schedulesBefore.length} dueAt=${scheduledDueAt}`,
  )
  await evidence.proof(session, 'thread-schedule-set', { threadId, scheduledDueAt })

  // ---------------------------------------------------------------- 4. 等待 FSRS-7 Again（约 3.3 秒）自然到期，从今日学习台进入复查页作答
  const todayBefore = await waitFor(async () => {
    const res = await apiGet(session, '/api/review/today')
    if (res.status !== 200) return null
    return res.json.items?.some((item) => item.card_id === expectedCardId) ? res.json : null
  }, { timeoutMs: 25000, intervalMs: 300, label: `due card ${expectedCardId} on /api/review/today` })
  await evidence.writeJson('api-review-today-before.json', todayBefore)

  // 从侧栏真实入口回今日学习台
  await session.click(await waitForSelector(session, 'a[href="/"]'))
  await waitForUrl(session, 'tauri://localhost/')
  const dueLink = await waitForSelector(
    session,
    `[data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
    { timeoutMs: 20000, label: 'today due card link' },
  )
  await evidence.proof(session, 'today-desk-due-card', { cardId: expectedCardId })

  await session.click(dueLink)
  await waitForUrl(session, '/review/due/')
  await waitForSelector(session, '[data-testid="due-review-phase"][data-phase="answering"]', { timeoutMs: 20000 })
  await waitForText(session, '函数定义的三个必要条件')
  await evidence.proof(session, 'due-review-question', { cardId: expectedCardId })

  await fillField(session, '[data-testid="due-review-answer"]', PRECISE_ANSWER)

  // 后端 REVIEW_WINDOW 为 3 分钟（180s）：需越过首次错答后的 3 分钟窗口，到期作答才会
  // 计入当日复查配额并推进 FSRS card 的 review_count 与 due_at。
  const windowClearAt = Date.parse(cardBefore.due_at) + 180_000
  const waitMs = Math.max(0, windowClearAt - Date.now())
  await evidence.action('wait-review-window', { waitMs, untilIso: new Date(windowClearAt).toISOString() })
  while (Date.now() < windowClearAt) {
    const chunkMs = Math.min(25_000, Math.max(200, windowClearAt - Date.now()))
    await new Promise((resolve) => setTimeout(resolve, chunkMs))
    await session.getUrl()
  }

  await clickByText(session, '提交答案', { selector: '[data-testid="due-review-phase"] button' })
  await waitForSelector(session, '[data-testid="due-review-phase"][data-phase="feedback"]', { timeoutMs: 25000 })

  const verdictEl = await waitForSelector(session, '[data-testid="due-review-verdict"]')
  const verdictText = await textOf(session, verdictEl)
  check('due-review-verdict-correct', verdictText.includes('正确'), `verdict=${JSON.stringify(verdictText)}`)

  const remainingEl = await waitForSelector(session, '[data-testid="due-review-remaining"]', { timeoutMs: 15000 })
  const remainingText = await textOf(session, remainingEl)
  check('due-review-remaining-zero', remainingText.includes('0'), `remaining=${JSON.stringify(remainingText)}`)
  await evidence.proof(session, 'due-review-feedback', { cardId: expectedCardId })

  // ---------------------------------------------------------------- 5. 返回今日学习台，确认到期卡队列已清空
  await session.click(await waitForSelector(session, '[data-testid="due-review-exit"]'))
  await waitForUrl(session, 'tauri://localhost/')
  await waitForSelector(session, '[data-testid="today-review-card"]')
  // 断言的是「今日到期卡」一栏，不是整张复查卡：第 3 步启动的那次手动演练会话本来就
  // 该留在今日学习台的「复习会话」下（可继续，状态 进行中），它会一直占据
  // `today-review-list`。以前这里断言整张卡空，所以 nightly 从 2026-12-03 起一直红
  // （失败现场：`today-review-list` 里就是那次会话，而 `today-due-empty` 已经在了）。
  await waitEmptyState(session, 'today-due-empty', 'due queue emptied after review')
  const dueListsAfterReview = await session.findElements('[data-testid="today-due-list"]')
  check(
    'due-queue-cleared-after-review',
    dueListsAfterReview.length === 0,
    `due lists=${dueListsAfterReview.length} cardId=${expectedCardId}`,
  )
  await evidence.proof(session, 'today-desk-after-due-review', { cardId: expectedCardId })

  const cardsAfterReview = await evidence.db(
    'fsrs-after-review',
    'SELECT id, objective_version_id, state, due_at, review_count FROM fsrs_cards',
  )
  const cardAfter = cardsAfterReview.find((row) => row.id === expectedCardId)
  check(
    'fsrs-card-advanced-after-review',
    Boolean(cardAfter) && cardAfter.review_count === 2 && cardAfter.due_at > cardBefore.due_at,
    `before=${cardBefore.due_at} after=${cardAfter?.due_at} count=${cardAfter?.review_count}`,
  )

  const reviewAttempts = await evidence.db(
    'release-review-attempts',
    'SELECT attempt_id, card_id, counts_toward_daily_limit FROM release_review_attempts',
  )
  check(
    'release-review-attempt-recorded',
    reviewAttempts.some((row) => row.card_id === expectedCardId && row.counts_toward_daily_limit === 1),
    `attempts=${JSON.stringify(reviewAttempts)}`,
  )

  // ---------------------------------------------------------------- 6. 学习地图单元的一次复习会话：开始 → 作答 → 回读 → 结束
  // 这一段走的是资料侧入口：导入资料 → 组织教学 → 单元「为这个单元开始复习」→
  // 工作区 review 标签。它证明的是 #120 的用户路径，不是内部函数。
  const workspaceAnswer = '复习会话里的正式回答：定义域、对应法则、值域三个条件。'
  await session.click(await waitForSelector(session, 'a[href="/"]'))
  await waitForUrl(session, 'tauri://localhost/')
  await uploadFile(session, 'input[type="file"]', samplePath)
  const mapUrl = await waitForUrl(session, '/analysis/')
  const mapDocumentId = mapUrl.split('/analysis/')[1].split(/[?#]/)[0]
  await waitForText(session, '资料已可阅读，尚未组织教学')
  await clickByText(session, '组织教学', { selector: '[data-unit-list-status="unorganized"] button' })
  await waitForSelector(session, '[data-unit-list-status="ready"]', { timeoutMs: 40000 })
  await evidence.proof(session, 'review-entry-units-organized', { mapDocumentId })

  await clickByText(session, '为这个单元开始复习')
  await waitForUrl(session, '/learning')
  await waitForSelector(session, '[data-testid="review-view"]')
  // prepared 在打开时激活：出现作答区就说明服务端会话已经进入 active。
  await waitForSelector(session, '[data-testid="review-view"][data-state="active"]', { timeoutMs: 20000 })
  await waitForSelector(session, '[data-testid="review-answer-input"]', { timeoutMs: 15000 })
  await evidence.proof(session, 'review-workspace-active')

  const mapSessions = await apiGet(session, '/api/review-sessions?scopeKind=resource_section&limit=5')
  const workspaceSession = mapSessions.json.sessions?.[0]
  check(
    'workspace-session-active',
    workspaceSession?.state === 'active' && workspaceSession.scope?.documentId === mapDocumentId,
    `session=${JSON.stringify(workspaceSession && { id: workspaceSession.id, state: workspaceSession.state })}`,
  )
  const workspaceSessionId = workspaceSession.id

  await fillField(session, '[data-testid="review-answer-input"]', workspaceAnswer)
  await clickByText(session, '保存这条作答', { selector: '[data-testid="review-answer-form"] button' })
  const answeredSession = await waitFor(async () => {
    const res = await apiGet(session, `/api/review-sessions/${workspaceSessionId}`)
    const responses = res.json?.records?.responses ?? []
    return responses.length === 1 && responses[0].body === workspaceAnswer ? res.json : null
  }, { label: 'workspace answer recorded' })
  await evidence.writeJson('api-review-session-answered.json', answeredSession)
  check(
    'workspace-answer-bound-to-prompt',
    answeredSession.records.responses[0].promptId === answeredSession.records.prompts[0].id,
    `prompt=${answeredSession.records.prompts[0].id}`,
  )

  const savedResponses = await evidence.db(
    'review-responses',
    'SELECT session_id, prompt_id, body FROM review_session_responses',
  )
  check(
    'workspace-answer-in-db',
    savedResponses.some((row) => row.session_id === workspaceSessionId && row.body === workspaceAnswer),
    `rows=${savedResponses.length}`,
  )

  // 界面上的回答来自回读（不是本地草稿）：正文字段出现，输入框已清空。
  const answerParagraph = await waitForSelector(session, '[data-testid="review-response-body"]', {
    label: 'saved answer paragraph',
  })
  const answerParagraphText = await textOf(session, answerParagraph)
  check(
    'workspace-answer-visible-after-save',
    answerParagraphText.includes(workspaceAnswer),
    `text=${JSON.stringify(answerParagraphText.slice(0, 60))}`,
  )
  const draftAfterSave = await fieldValue(session, '[data-testid="review-answer-input"]')
  check('workspace-draft-cleared-after-save', draftAfterSave === '', `draft=${JSON.stringify(draftAfterSave)}`)
  await evidence.proof(session, 'review-workspace-answer-saved', { workspaceSessionId })

  await clickByText(session, '结束这一轮复习', { selector: '[data-testid="review-view"] button' })
  await waitForSelector(session, '[data-testid="review-completion-notice"]', { timeoutMs: 20000 })
  // 结束不是删除：结束后这条回答仍然可读。
  const answerAfterClose = await waitForSelector(session, '[data-testid="review-response-body"]')
  check(
    'workspace-answer-visible-after-close',
    (await textOf(session, answerAfterClose)).includes(workspaceAnswer),
    `closed answer paragraph missing the saved body`,
  )
  await evidence.proof(session, 'review-workspace-closed', { workspaceSessionId })
  const closedSession = await waitFor(async () => {
    const res = await apiGet(session, `/api/review-sessions/${workspaceSessionId}`)
    return res.json?.state === 'completed' ? res.json : null
  }, { label: 'workspace session completed' })
  check(
    'workspace-session-completed-keeps-answer',
    closedSession.records.responses.length === 1,
    `responses=${closedSession.records.responses.length}`,
  )

  // ---------------------------------------------------------------- 7. 重启后重读队列、会话与 schedule 一致性
  const restarted = await restartApp({
    session,
    port: state.port,
    runDir,
    createAppSession,
  })
  session = restarted.session
  context.session = session

  const todayAfterRestart = await apiGet(session, '/api/review/today')
  await evidence.writeJson('api-review-today-after-restart.json', todayAfterRestart.json)
  check(
    'today-queue-stays-empty-after-restart',
    Array.isArray(todayAfterRestart.json.items) && todayAfterRestart.json.items.length === 0,
    `items=${todayAfterRestart.json.items?.length}`,
  )

  const bundleAfterRestart = await apiGet(session, `/api/study-threads/${threadId}`)
  await evidence.writeJson('api-thread-after-restart.json', bundleAfterRestart.json)
  check(
    'thread-schedule-consistent-after-restart',
    bundleAfterRestart.json.schedule?.dueAt === scheduledDueAt,
    `before=${scheduledDueAt} after=${bundleAfterRestart.json.schedule?.dueAt}`,
  )

  const workspaceSessionAfterRestart = await apiGet(session, `/api/review-sessions/${workspaceSessionId}`)
  await evidence.writeJson('api-workspace-review-session-after-restart.json', workspaceSessionAfterRestart.json)
  check(
    'workspace-review-session-after-restart',
    workspaceSessionAfterRestart.json?.state === 'completed' &&
      workspaceSessionAfterRestart.json?.records?.responses?.length === 1,
    `state=${workspaceSessionAfterRestart.json?.state}`,
  )

  const sessionAfterRestart = await apiGet(session, `/api/review-sessions/${reviewSessionId}`)
  await evidence.writeJson('api-review-session-after-restart.json', sessionAfterRestart.json)
  check(
    'review-session-reloaded',
    sessionAfterRestart.status === 200 && sessionAfterRestart.json?.id === reviewSessionId,
    `status=${sessionAfterRestart.status} id=${sessionAfterRestart.json?.id}`,
  )

  const resumeLink = await waitForSelector(
    session,
    `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`,
  )
  await session.click(resumeLink)
  await waitForUrl(session, `/threads/${threadId}`)
  await session.click(await waitForSelector(session, '[data-testid="workbench-view-quiz"]'))
  await waitForSelector(session, '[aria-label="独立检验与复查"]')
  const resumedChallengeText = await textOf(session, await session.findElement('[aria-label="独立检验与复查"]'))
  check(
    'resumed-ui-shows-scheduled-date',
    resumedChallengeText.includes('复查排期：') && !resumedChallengeText.includes('复查排期：未排期'),
    `text=${JSON.stringify(resumedChallengeText.slice(0, 80))}`,
  )
  await evidence.proof(session, 'after-restart-review-consistent', { threadId, scheduledDueAt })

  // ---------------------------------------------------------------- 8. 隔离收尾
  const repoDataAfter = await repoDataFingerprint()
  await evidence.writeJson('repo-data-after.json', repoDataAfter)
  check(
    'repo-data-untouched',
    repoDataAfter.digest === repoDataBefore.digest,
    `before=${repoDataBefore.digest.slice(0, 12)} after=${repoDataAfter.digest.slice(0, 12)}`,
  )

  const countsAfter = await evidence.counts('after')
  check('no-provider-calls-in-run', countsAfter.provider_calls === 0, `provider_calls=${countsAfter.provider_calls}`)
  check('legacy-review-tasks-untouched', countsAfter.review_tasks === 0, `review_tasks=${countsAfter.review_tasks}`)
  await copyDiagnostics(runDir, evidence.dir)
  await evidence.writeJson('checks.json', results)

  return {
    notes: [
      `threadId=${threadId}`,
      `cardId=${expectedCardId}`,
      `scheduledDueAt=${scheduledDueAt}`,
      `workspaceReviewSessionId=${workspaceSessionId}`,
      `proofs=${evidence.proofs.length}`,
      'model: none (provider_calls=0); cross-day released transition requires UTC day rollover (NOT RUN)',
    ],
    facts: { threadId, cardId: expectedCardId, scheduledDueAt, reviewSessionId, workspaceSessionId },
  }
}
