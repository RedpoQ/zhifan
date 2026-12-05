/**
 * #442 跨重启继续学（桌面）：答错的题真的进了队列，关掉再打开还能接着做。
 *
 * 两个验收项各自一个证据目录（`evidence/a-wrong-answer-queued/`、
 * `evidence/b-resume-and-continue/`），因为它们证明的是两件不同的事：
 *
 * A. 错题入队（跨重启）：能力目标答错 → FSRS 卡 `release:objective:<version>`
 *    带着本次的 `due_at` 进今日到期队列 → 关闭应用 → 重开 → 队列里仍是**同一张卡、
 *    同一个 `due_at`**（没有被重建成新卡，也没有丢）。
 * B. 回来再做（跨天继续）：从今日学习台点该卡 → 到期卡页指向**同一个 objective
 *    版本**，原线程没有被新建 → 原作答记录（同一个 attempt id）在证据账本里仍可读 →
 *    作答一次 → `review_count` +1、`due_at` 前移 → 再关闭重开 → 线程仍只有一条、
 *    作答仍只有两条、`due_at` 停在前移后的值。
 *
 * 到期与判分都不靠等待真实日历：A 的错答本身就是 FSRS `Again`（`due_at` 落在几秒后），
 * B 的再答要越过后端 `REVIEW_WINDOW`（3 分钟）才会记一次评分，这段时长按第一条
 * Attempt 的 `created_at` 计算并写进证据，不改库、不注入时钟。
 *
 * 关闭动作是本次唯一证不到的用户动作，见 `probeClosePaths()` 与被记为 FAIL 的
 * `close-via-app-own-control` 一行：本产品没有应用内退出控件，窗口标题栏由 WSLg 的
 * Weston 合成、WebDriver 点不到，Tauri 的 `window.close()` 又被 ACL 拒绝。因此这里
 * 用框架既有的重启路径（删会话 → 驱动关掉应用 → 同一数据根新开进程，见 `closeAndReopen()`），并把
 * 「这不是应用自己的关闭控件」作为事实写进 result.json，不降级成通过。
 */

import { readFile, readdir } from 'node:fs/promises'
import path from 'node:path'

import {
  clickByText,
  fillField,
  makeChecker,
  textOf,
  waitForSelector,
  waitForText,
  waitForUrl,
} from '../lib/act.mjs'
import { copyDiagnostics, createAppSession, repoDataFingerprint } from '../lib/run.mjs'
import { apiGet, waitFor } from '../lib/w3c.mjs'

export const meta = {
  id: 'restart-continue-journey',
  title:
    '跨重启继续学：错答入队（同一 cardId/due_at 跨关闭）→ 到期卡回到原 objective 版本与原作答 → 再答推进 due_at → 重开无重复线程/重复作答',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none (isolated data root, no provider row, no key in env)',
}

const PRECISE_ANSWER = '三个必要条件：定义域、对应法则、值域。'
const WRONG_ANSWER = '这是与冻结判据无关的错误回答。'
/** 后端 `REVIEW_WINDOW`：同一 scope 内两次作答相差不到 3 分钟时，后一次不记评分。 */
const REVIEW_WINDOW_MS = 180_000
const REVIEW_WINDOW_MARGIN_MS = 5_000
/** 应用自己的退出控件在本产品里可能出现的文案；查不到就如实记 FAIL。 */
const QUIT_LABELS = new Set(['退出', '退出知返', '退出应用', '关闭应用', '关闭窗口', '关闭知返', 'Quit', 'Close'])
/** 应用走完自身退出路径时诊断日志里一定有的固定事件码。 */
const OWN_EXIT_EVENTS = ['window.close_requested', 'app.exit_requested', 'process.exit']

export default async function run(context) {
  const { runDir, evidence, state } = context
  let { session } = context
  const { check: assert, results } = makeChecker(evidence)

  /**
   * 每条断言报上它属于哪条验收项。
   *
   * 两个场景各自一个证据目录，读者要能回答「这几条证的是 A 还是 B」；`common`
   * 是不属于任何单项的隔离与收尾断言。
   */
  let currentScope = 'common'
  const check = (name, condition, detail = '') => {
    try {
      return assert(name, condition, detail)
    } finally {
      const row = results.at(-1)
      if (row && row.name === name && !row.scenario) row.scenario = currentScope
    }
  }

  /**
   * 不中断地记一行结果。
   *
   * `check()` 在首个失败处抛出，这对必须停下的断言是对的；但「应用自己的关闭控件
   * 在本通道做不到」不应该把后面的 A3/A4 与整个 B 一起埋掉——那会让一次运行只剩
   * 一个失败字符串，读者无法判断其余承诺是否成立。这一行照样进 checks.json 并决定
   * 最终 status：FAIL 就是 FAIL，只是它不吞掉后面的证据。
   */
  const record = (name, pass, detail, extra = {}) => {
    results.push({ name, pass: Boolean(pass), detail, scenario: currentScope, ...extra })
    return Boolean(pass)
  }

  const scenarioA = await evidence.scope('a-wrong-answer-queued', {
    title: '场景 A 错题入队（跨重启）：答错 → 队列里有这张卡 → 关闭 → 重开仍是同一 cardId 与 due_at',
  })
  const scenarioB = await evidence.scope('b-resume-and-continue', {
    title: '场景 B 回来再做：今日学习台点卡 → 原 objective 版本与原作答 → 再答推进 due_at → 重开无重复',
  })

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)
  const countsBefore = await evidence.counts('before')
  const cardsBefore = await scenarioA.db('fsrs-cards-before', 'SELECT id, due_at, review_count FROM fsrs_cards')
  const threadsBefore = await scenarioA.db('study-threads-before', 'SELECT id, title FROM study_threads')

  // ---------------------------------------------------------------- 0. 隔离前提
  const homeUrl = await session.getUrl()
  check('app-url-is-tauri', homeUrl.startsWith('tauri://localhost'), `url=${homeUrl}`)
  await waitForText(session, '今日学习台')
  await waitForSelector(session, '[data-testid="today-review-card"]')
  await waitForSelector(session, '[data-testid="today-review-empty"]', { label: 'initial empty review card' })
  check('starts-with-no-threads', countsBefore.study_threads === 0, `study_threads=${countsBefore.study_threads}`)
  check('starts-with-no-fsrs-cards', cardsBefore.length === 0, `cards=${JSON.stringify(cardsBefore)}`)
  check('starts-with-no-review-tasks', countsBefore.review_tasks === 0, `review_tasks=${countsBefore.review_tasks}`)

  // ================================================================ 场景 A
  currentScope = 'A'
  // ---------------------------------------------------------------- A1. 真实路径答错一道题
  await fillField(session, '#today-topic-input', '函数定义的三个必要条件')
  await clickByText(session, '开始学习', { selector: '[data-testid="today-quick-start"] button' })
  await waitForUrl(session, '/threads/')
  const threadId = (await session.getUrl()).split('/threads/')[1].split(/[?#]/)[0]
  check('thread-created', Boolean(threadId), `threadId=${threadId}`)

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
  const receipt = await waitForSelector(session, '[data-testid="objective-answer-receipt"]', { timeoutMs: 30000 })
  const receiptResult = await session.getAttribute(receipt, 'data-answer-result')
  check('wrong-answer-judged-wrong', receiptResult === 'wrong', `result=${receiptResult}`)

  const counterRecord = await waitForSelector(session, '[data-testid="objective-evidence-record"][data-contribution="counter"]')
  const wrongAttemptId = await session.getAttribute(counterRecord, 'data-attempt-id')
  check('wrong-answer-recorded-in-ledger', Boolean(wrongAttemptId), `attemptId=${wrongAttemptId}`)
  await scenarioA.proof(session, 'wrong-answer-receipt', { threadId, sealedVersionId, wrongAttemptId })

  // ---------------------------------------------------------------- A1'. 服务端排期：这张卡带着本次 due_at 进队列
  const expectedCardId = `release:objective:${sealedVersionId}`
  const queueBeforeClose = await waitFor(async () => {
    const res = await apiGet(session, '/api/review/today')
    if (res.status !== 200) return null
    const item = (res.json.items ?? []).find((row) => row.card_id === expectedCardId)
    return item ? res.json : null
  }, { timeoutMs: 30000, intervalMs: 300, label: `due card ${expectedCardId} on /api/review/today` })
  await scenarioA.writeJson('api-review-today-before-close.json', queueBeforeClose)
  const queuedItem = queueBeforeClose.items.find((row) => row.card_id === expectedCardId)
  check(
    'wrong-answer-queues-the-card',
    queuedItem.objective_version_id === sealedVersionId,
    `item=${JSON.stringify({ card_id: queuedItem.card_id, due_at: queuedItem.due_at, target: queuedItem.objective_version_id })}`,
  )

  const attemptsBeforeClose = await scenarioA.db(
    'answer-attempts-before-close',
    'SELECT id, question_id, result, created_at FROM answer_attempts ORDER BY created_at',
  )
  const wrongAttemptRow = attemptsBeforeClose.find((row) => row.id === wrongAttemptId)
  check('wrong-attempt-persisted', Boolean(wrongAttemptRow), `row=${JSON.stringify(wrongAttemptRow)}`)
  await scenarioA.writeJson('due-at-source.json', {
    method: 'none',
    note: 'A 的错答本身就是 FSRS Again：due_at 由服务端写在几秒后，不需要改库或受控时钟',
    cardId: expectedCardId,
    dueAtBeforeClose: queuedItem.due_at,
  })

  // 今日学习台的到期卡：界面上真的能看到，不只是 API 里有。
  await session.click(await waitForSelector(session, 'a[href="/"]'))
  await waitForUrl(session, 'tauri://localhost/')
  const dueLinkBefore = await waitForSelector(
    session,
    `[data-testid="today-review-card"] [data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
    { timeoutMs: 25000, label: 'today due card link for the wrong answer' },
  )
  const dueHrefBefore = await session.getAttribute(dueLinkBefore, 'href')
  check('today-desk-shows-queued-card', Boolean(dueHrefBefore), `href=${dueHrefBefore}`)
  await scenarioA.proof(session, 'today-desk-before-close', { cardId: expectedCardId, dueAt: queuedItem.due_at })

  // ---------------------------------------------------------------- A2. 关闭应用（探针 + 如实记账）
  const closeProbe = await probeClosePaths(session)
  await scenarioA.writeJson('close-paths.json', closeProbe)

  const firstReopen = await closeAndReopen({ session, port: state.port, runDir })
  session = firstReopen.session
  context.session = session
  const appended = firstReopen.appended
  await scenarioA.writeText('diagnostics-on-close.log', appended.join('\n') + '\n')
  const ownExitEvents = OWN_EXIT_EVENTS.filter((event) => appended.some((line) => line.includes(event)))
  await scenarioA.writeJson('close-aftermath.json', {
    mechanism: 'DELETE /session -> WebKitWebDriver closes the app -> new session on the same data root',
    diagnosticsLinesWhileClosing: appended.length,
    diagnosticsWhileClosing: appended,
    ownExitEvents,
    strayWorkersAfterClose: firstReopen.strayAfterClose,
  })

  record(
    'close-via-app-own-control',
    false,
    `${closeProbe.verdict}（应用内退出控件候选 ${closeProbe.inAppQuit.candidates} 个可交互控件、命中 ${closeProbe.inAppQuit.matches.length} 个；`
      + `window.__TAURI__.window.getCurrentWindow().close() → ${closeProbe.tauriClose.requested} / ${closeProbe.tauriClose.outcome}）`,
    { kind: 'channel-capability' },
  )
  record(
    'app-own-exit-path-observed',
    ownExitEvents.length > 0,
    `关闭窗口期内应用诊断日志写了 ${appended.length} 行，自身退出事件=${JSON.stringify(ownExitEvents)}`
      + `（${OWN_EXIT_EVENTS.join(' / ')} 一个都没有）；说明这次关闭走的是驱动，不是应用自己的关闭路径`,
    { kind: 'observation' },
  )

  // ---------------------------------------------------------------- A3/A4. 重开后仍是同一张卡、同一个 due_at
  const homeAfterRestart = await session.getUrl()
  check('reopened-app-is-tauri', homeAfterRestart.startsWith('tauri://localhost'), `url=${homeAfterRestart}`)
  await waitForText(session, '今日学习台')

  const queueAfterRestart = await apiGet(session, '/api/review/today')
  await scenarioA.writeJson('api-review-today-after-restart.json', queueAfterRestart.json)
  const queuedAfter = (queueAfterRestart.json.items ?? []).find((row) => row.card_id === expectedCardId)
  check('queued-card-survives-restart', Boolean(queuedAfter), `items=${JSON.stringify((queueAfterRestart.json.items ?? []).map((row) => row.card_id))}`)
  check(
    'due-at-identical-across-close',
    queuedAfter.due_at === queuedItem.due_at,
    `before=${queuedItem.due_at} after=${queuedAfter.due_at}`,
  )

  const dueLinkAfter = await waitForSelector(
    session,
    `[data-testid="today-review-card"] [data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
    { timeoutMs: 25000, label: 'today due card link after restart' },
  )
  check(
    'today-desk-shows-card-after-restart',
    (await session.getAttribute(dueLinkAfter, 'href')) === dueHrefBefore,
    `href=${await session.getAttribute(dueLinkAfter, 'href')}`,
  )
  await scenarioA.proof(session, 'today-desk-after-restart', { cardId: expectedCardId, dueAt: queuedAfter.due_at })

  const cardsAfterRestart = await scenarioA.db(
    'fsrs-cards-after-restart',
    'SELECT id, objective_version_id, state, due_at, review_count, created_at, updated_at FROM fsrs_cards',
  )
  check('single-card-not-rebuilt', cardsAfterRestart.length === 1, `cards=${JSON.stringify(cardsAfterRestart.map((row) => row.id))}`)
  const cardAfterRestart = cardsAfterRestart.find((row) => row.id === expectedCardId)
  check(
    'card-identity-and-due-at-unchanged',
    cardAfterRestart?.due_at === queuedItem.due_at && cardAfterRestart?.review_count === 1,
    `before=${queuedItem.due_at} after=${cardAfterRestart?.due_at} count=${cardAfterRestart?.review_count} created=${cardAfterRestart?.created_at}`,
  )

  const threadsAfterRestart = await scenarioA.db('study-threads-after-restart', 'SELECT id, title, objective_version_id FROM study_threads')
  check(
    'no-duplicate-thread-after-restart',
    threadsAfterRestart.length === threadsBefore.length + 1 && threadsAfterRestart.some((row) => row.id === threadId),
    `threads=${JSON.stringify(threadsAfterRestart.map((row) => row.id))}`,
  )
  await scenarioA.counts('after-restart')

  // ================================================================ 场景 B
  currentScope = 'B'
  // ---------------------------------------------------------------- B1. 从今日学习台进入该卡，目标仍是同一个 objective 版本
  const dueLinkForB = await waitForSelector(
    session,
    `[data-testid="today-review-card"] [data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
    { timeoutMs: 25000, label: 'today due card link for scenario B' },
  )
  await session.click(dueLinkForB)
  await waitForUrl(session, '/review/due/')
  await waitForSelector(session, '[data-testid="due-review-phase"][data-phase="answering"]', { timeoutMs: 20000 })
  await waitForText(session, '函数定义的三个必要条件')
  await scenarioB.proof(session, 'due-card-opened', { cardId: expectedCardId })

  const target = await apiGet(session, `/api/review/today/${encodeURIComponent(expectedCardId)}`)
  await scenarioB.writeJson('api-due-target.json', target.json)
  check(
    'due-card-targets-the-original-objective',
    target.json.objective_version_id === sealedVersionId && target.json.card_id === expectedCardId,
    `target=${JSON.stringify({ cardId: target.json.card_id, objectiveVersionId: target.json.objective_version_id, dueAt: target.json.due_at })}`,
  )
  check(
    'due-card-keeps-its-due-at',
    target.json.due_at === queuedItem.due_at,
    `before=${queuedItem.due_at} target=${target.json.due_at}`,
  )

  // 原作答记录：回到同一条线程（不是新建），证据账本里仍是那次错答的 Attempt。
  await session.click(await waitForSelector(session, '[data-testid="due-review-exit"]'))
  await waitForUrl(session, 'tauri://localhost/')
  const resumeLink = await waitForSelector(
    session,
    `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`,
    { timeoutMs: 20000, label: 'continue card entry for the original thread' },
  )
  await session.click(resumeLink)
  await waitForUrl(session, `/threads/${threadId}`)
  await session.click(await waitForSelector(session, '[data-testid="workbench-view-quiz"]'))
  await waitForSelector(session, '[data-testid="thread-objective-section"]')
  const resumedVersionId = await waitFor(async () => {
    const section = await session.findElement('[data-testid="thread-objective-section"]')
    return session.getAttribute(section, 'data-objective-version-id')
  }, { label: 'resumed objective version id' })
  check('resumed-thread-keeps-objective-version', resumedVersionId === sealedVersionId, `before=${sealedVersionId} after=${resumedVersionId}`)

  const ledgerAttempts = await waitFor(async () => {
    const records = await session.findElements('[data-testid="objective-evidence-record"]')
    const ids = []
    for (const row of records) ids.push(await session.getAttribute(row, 'data-attempt-id'))
    return ids.includes(wrongAttemptId) ? ids : null
  }, { timeoutMs: 20000, label: `original attempt ${wrongAttemptId} in the ledger` })
  check(
    'original-answer-visible-after-reopen',
    ledgerAttempts.includes(wrongAttemptId),
    `ledger=${JSON.stringify(ledgerAttempts)} wrongAttempt=${wrongAttemptId}`,
  )
  await scenarioB.proof(session, 'original-answer-in-original-thread', { threadId, wrongAttemptId })

  const threadAfterReopen = await apiGet(session, `/api/study-threads/${threadId}`)
  await scenarioB.writeJson('api-thread-after-reopen.json', threadAfterReopen.json)
  check(
    'thread-id-unchanged-after-reopen',
    threadAfterReopen.json.thread.id === threadId && threadAfterReopen.json.thread.objectiveVersionId === sealedVersionId,
    `id=${threadAfterReopen.json.thread.id} objective=${threadAfterReopen.json.thread.objectiveVersionId}`,
  )

  // ---------------------------------------------------------------- B2. 再答一次：越过 3 分钟窗口后 due_at 前移
  await session.click(await waitForSelector(session, 'a[href="/"]'))
  await waitForUrl(session, 'tauri://localhost/')
  const dueLinkForAnswer = await waitForSelector(
    session,
    `[data-testid="today-review-card"] [data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
    { timeoutMs: 25000, label: 'today due card link before the second answer' },
  )
  await session.click(dueLinkForAnswer)
  await waitForUrl(session, '/review/due/')
  await waitForSelector(session, '[data-testid="due-review-phase"][data-phase="answering"]', { timeoutMs: 20000 })
  await fillField(session, '[data-testid="due-review-answer"]', PRECISE_ANSWER)

  // 后端 `REVIEW_WINDOW` 是 3 分钟：同一 scope 内第一次作答（这条线程的错答）之后
  // 不到 3 分钟的第二次作答只记 Attempt，不记评分。等过窗口，评分才会写进 FSRS。
  const windowClearAt = Date.parse(wrongAttemptRow.created_at) + REVIEW_WINDOW_MS + REVIEW_WINDOW_MARGIN_MS
  const waitMs = Math.max(0, windowClearAt - Date.now())
  await scenarioB.action('wait-review-window', { waitMs, untilIso: new Date(windowClearAt).toISOString(), anchor: wrongAttemptRow.created_at })
  while (Date.now() < windowClearAt) {
    const chunkMs = Math.min(25_000, Math.max(200, windowClearAt - Date.now()))
    await new Promise((resolve) => setTimeout(resolve, chunkMs))
    await session.getUrl()
  }

  await clickByText(session, '提交答案', { selector: '[data-testid="due-review-phase"] button' })
  await waitForSelector(session, '[data-testid="due-review-phase"][data-phase="feedback"]', { timeoutMs: 25000 })
  const verdictText = await textOf(session, await waitForSelector(session, '[data-testid="due-review-verdict"]'))
  check('second-answer-judged-correct', verdictText.includes('正确'), `verdict=${JSON.stringify(verdictText)}`)
  await scenarioB.proof(session, 'second-answer-feedback', { cardId: expectedCardId })

  const cardsAfterAnswer = await scenarioB.db(
    'fsrs-cards-after-answer',
    'SELECT id, state, due_at, review_count, last_review_at FROM fsrs_cards',
  )
  const cardAfterAnswer = cardsAfterAnswer.find((row) => row.id === expectedCardId)
  check(
    'review-count-increased',
    cardAfterAnswer?.review_count === 2,
    `count=${cardAfterAnswer?.review_count} (was 1)`,
  )
  check(
    'due-at-advanced',
    Boolean(cardAfterAnswer?.due_at) && cardAfterAnswer.due_at > cardAfterRestart.due_at,
    `before=${cardAfterRestart.due_at} after=${cardAfterAnswer?.due_at}`,
  )

  const historyAfterAnswer = await scenarioB.db(
    'fsrs-review-history',
    'SELECT card_id, rating, reviewed_at FROM fsrs_review_history ORDER BY reviewed_at',
  )
  check(
    'fsrs-history-has-both-ratings',
    historyAfterAnswer.length === 2 && historyAfterAnswer.some((row) => row.rating === 1) && historyAfterAnswer.some((row) => row.rating === 3),
    `history=${JSON.stringify(historyAfterAnswer)}`,
  )

  const attemptsAfterAnswer = await scenarioB.db(
    'answer-attempts-after-answer',
    'SELECT id, result, created_at FROM answer_attempts ORDER BY created_at',
  )
  check(
    'second-attempt-recorded-once',
    attemptsAfterAnswer.length === 2,
    `attempts=${JSON.stringify(attemptsAfterAnswer.map((row) => ({ id: row.id, result: row.result })))}`,
  )
  await scenarioB.writeJson('due-at-advance.json', {
    cardId: expectedCardId,
    dueAtBeforeSecondAnswer: cardAfterRestart.due_at,
    dueAtAfterSecondAnswer: cardAfterAnswer.due_at,
    reviewCountBefore: cardAfterRestart.review_count,
    reviewCountAfter: cardAfterAnswer.review_count,
  })

  const queueAfterAnswer = await apiGet(session, '/api/review/today')
  check(
    'queue-cleared-after-answer',
    !(queueAfterAnswer.json.items ?? []).some((row) => row.card_id === expectedCardId),
    `items=${JSON.stringify((queueAfterAnswer.json.items ?? []).map((row) => row.card_id))}`,
  )

  await session.click(await waitForSelector(session, '[data-testid="due-review-exit"]'))
  await waitForUrl(session, 'tauri://localhost/')
  await waitForSelector(session, '[data-testid="today-review-card"]')
  const dueLinksAfterAnswer = await session.findElements(
    `[data-testid="today-review-card"] [data-testid="today-due-list"] a[href*="${encodeURIComponent(expectedCardId)}"]`,
  )
  check('due-link-gone-after-answer', dueLinksAfterAnswer.length === 0, `links=${dueLinksAfterAnswer.length}`)
  await scenarioB.proof(session, 'today-desk-after-second-answer', { cardId: expectedCardId })

  // ---------------------------------------------------------------- B3/B4. 再关闭重开：没有重复线程、重复作答，due_at 停在前移后的值
  const secondCloseProbe = await probeClosePaths(session)
  await scenarioB.writeJson('close-paths.json', secondCloseProbe)
  const secondReopen = await closeAndReopen({ session, port: state.port, runDir })
  session = secondReopen.session
  context.session = session
  await scenarioB.writeJson('close-aftermath.json', {
    mechanism: 'DELETE /session -> new session on the same data root',
    diagnosticsLinesWhileClosing: secondReopen.appended.length,
    ownExitEvents: OWN_EXIT_EVENTS.filter((event) => secondReopen.appended.some((line) => line.includes(event))),
    strayWorkersAfterClose: secondReopen.strayAfterClose,
  })
  await waitForText(session, '今日学习台')
  await waitForSelector(session, '[data-testid="today-review-card"]')

  const threadsAfterSecondRestart = await scenarioB.db(
    'study-threads-after-second-restart',
    'SELECT id, title, objective_version_id FROM study_threads',
  )
  check(
    'still-one-thread-after-second-restart',
    threadsAfterSecondRestart.length === 1 && threadsAfterSecondRestart[0].id === threadId,
    `threads=${JSON.stringify(threadsAfterSecondRestart.map((row) => row.id))}`,
  )

  const attemptsAfterSecondRestart = await scenarioB.db(
    'answer-attempts-after-second-restart',
    'SELECT id, result, created_at FROM answer_attempts ORDER BY created_at',
  )
  check(
    'attempt-count-unchanged-after-second-restart',
    attemptsAfterSecondRestart.length === attemptsAfterAnswer.length,
    `before=${attemptsAfterAnswer.length} after=${attemptsAfterSecondRestart.length}`,
  )

  const cardsAfterSecondRestart = await scenarioB.db(
    'fsrs-cards-after-second-restart',
    'SELECT id, state, due_at, review_count FROM fsrs_cards',
  )
  const cardFinal = cardsAfterSecondRestart.find((row) => row.id === expectedCardId)
  check(
    'due-at-stays-advanced-after-second-restart',
    cardFinal?.due_at === cardAfterAnswer.due_at && cardFinal?.review_count === 2,
    `expected=${cardAfterAnswer.due_at} actual=${cardFinal?.due_at} count=${cardFinal?.review_count}`,
  )

  const queueAfterSecondRestart = await apiGet(session, '/api/review/today')
  await scenarioB.writeJson('api-review-today-after-second-restart.json', queueAfterSecondRestart.json)
  check(
    'card-not-queued-again-after-restart',
    !(queueAfterSecondRestart.json.items ?? []).some((row) => row.card_id === expectedCardId),
    `items=${JSON.stringify((queueAfterSecondRestart.json.items ?? []).map((row) => row.card_id))}`,
  )
  await scenarioB.proof(session, 'today-desk-after-second-restart', { cardId: expectedCardId })

  const resumeAfterSecondRestart = await waitForSelector(
    session,
    `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`,
    { timeoutMs: 20000, label: 'continue card entry after the second restart' },
  )
  await session.click(resumeAfterSecondRestart)
  await waitForUrl(session, `/threads/${threadId}`)
  await session.click(await waitForSelector(session, '[data-testid="workbench-view-quiz"]'))
  await waitForSelector(session, '[data-testid="thread-objective-section"]')
  const finalLedger = await waitFor(async () => {
    const records = await session.findElements('[data-testid="objective-evidence-record"]')
    const ids = []
    for (const row of records) ids.push(await session.getAttribute(row, 'data-attempt-id'))
    return ids.length >= 2 ? ids : null
  }, { timeoutMs: 20000, label: 'two ledger records after the second restart' })
  check(
    'both-attempts-visible-in-one-ledger',
    finalLedger.length === 2 && finalLedger.includes(wrongAttemptId),
    `ledger=${JSON.stringify(finalLedger)}`,
  )
  await scenarioB.proof(session, 'original-thread-after-second-restart', { threadId })

  // ================================================================ 收尾
  currentScope = 'common'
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
  await copyDiagnostics(runDir, scenarioA.dir, 'app-diagnostics.log')
  await copyDiagnostics(runDir, scenarioB.dir, 'app-diagnostics.log')
  await evidence.writeJson('checks.json', results)
  await writeScopeVerdict(scenarioA, 'A 错题入队（跨重启）', results, 'A')
  await writeScopeVerdict(scenarioB, 'B 回来再做（跨天继续）', results, 'B')

  const gapRow = results.find((row) => row.name === 'close-via-app-own-control')
  const gaps = gapRow && !gapRow.pass
    ? [
        {
          item: 'A2 用应用自己的关闭控件退出',
          kind: 'channel-capability',
          message: closeProbe.verdict,
          attempt: closeProbe,
          replacement: 'restartApp(): DELETE /session → 驱动关掉应用 → 同一数据根新开进程（不是 kill -9，也不是应用内控件）',
          recommendation:
            '在 Linux 通道上要证 A2，需要产品露出一个应用内退出控件（例如设置页「退出知返」），'
            + '或给自动化通道一条既定的关窗路径；Windows cua 通道点窗口自身关闭按钮的路径已在 #425 验过。',
        },
      ]
    : []

  return {
    ...(gapRow && !gapRow.pass
      ? {
          status: 'FAIL',
          failure:
            'A2 无法执行：产品没有应用内退出控件，WebDriver 点不到 WSLg 合成的窗口标题栏，'
            + 'Tauri window.close() 被 ACL 拒绝（详见 close-paths.json）。其余 A1/A3/A4 与整个场景 B 的断言均已通过。',
        }
      : {}),
    notes: [
      `threadId=${threadId}`,
      `cardId=${expectedCardId}`,
      `dueAtBeforeClose=${queuedItem.due_at}`,
      `dueAtAfterSecondAnswer=${cardAfterAnswer?.due_at}`,
      `wrongAttemptId=${wrongAttemptId}`,
      `scenarioA=${path.relative(runDir, scenarioA.dir)}`,
      `scenarioB=${path.relative(runDir, scenarioB.dir)}`,
      `close-mechanism=${closeProbe.mechanismUsed}；关闭窗口期应用自身退出事件=${JSON.stringify(ownExitEvents)}`,
      `stray-workers-after-close=${firstReopen.strayAfterClose.length} (${firstReopen.strayAfterClose.map((row) => row.pid).join(',') || 'none'})`,
      'model: none (provider_calls=0); A2 用应用自己的关闭控件 NOT REACHABLE（见 gaps）',
    ],
    gaps,
    facts: {
      threadId,
      cardId: expectedCardId,
      objectiveVersionId: sealedVersionId,
      wrongAttemptId,
      dueAtBeforeClose: queuedItem.due_at,
      dueAtAfterSecondAnswer: cardAfterAnswer?.due_at,
    },
  }
}

/**
 * 关掉再打开，并把「窗口期内应用自己写了什么」取下来。
 *
 * 这是框架 `restartApp()` 的同一条路径（删会话 → 驱动关掉应用 → 同一数据根新开会话），
 * 只在两步之间多读一次诊断日志：日志是追加写的，先记行数，删会话后再读，取到的就是
 * 被关掉那个进程的临终日志，不混入新进程的 `process.start`。
 */
async function closeAndReopen({ session, port, runDir }) {
  const before = await readDiagnostics(runDir)
  await session.delete()
  await new Promise((resolve) => setTimeout(resolve, 1500))
  const whileClosing = await readDiagnostics(runDir)
  // 关掉之后、重开之前取一次：这时候还在跑的 worker 一定是上一个进程留下的孤儿，
  // 而不是新会话刚拉起来的那个。孤儿 worker 会让「重开后读到的库」变成旧进程的视图。
  const strayAfterClose = await processesMentioning(runDir)
  const reopened = await createAppSession({ port, runDir })
  return {
    session: reopened.session,
    url: reopened.url,
    appended: whileClosing.slice(before.length),
    strayAfterClose,
  }
}

/**
 * 探「应用自己的关闭控件」这条路径，并把每条子尝试的实测结果留下来。
 *
 * 三条都真的执行了（不是读源码推断）：页面上有没有名字是退出/关闭的控件、
 * `window.__TAURI__.window.getCurrentWindow().close()` 的返回、以及这条通道上谁也点不到
 * 的窗口标题栏。`verdict` 直接写进 checks.json 的失败详情，读者不必读源码就能判断这是
 * 应用缺陷还是通道能力不足。
 */
async function probeClosePaths(session) {
  const elements = await session.findElements('button, a, [role="button"], [role="menuitem"]')
  const matches = []
  for (const element of elements) {
    const label = (await textOf(session, element).catch(() => '')).trim()
    const aria = (await session.getAttribute(element, 'aria-label').catch(() => null)) ?? ''
    if (QUIT_LABELS.has(label) || QUIT_LABELS.has(aria.trim())) matches.push(label || aria)
  }

  const tauriClose = await tauriWindowCloseOutcome(session)

  return {
    inAppQuit: { candidates: elements.length, matches },
    tauriClose,
    windowChrome:
      'WSLg/Weston 合成窗口标题栏；本机 X 树里没有知返窗口（GTK 走 Wayland），WebDriver 只能操作页面内容',
    mechanismUsed: 'DELETE /session（closeAndReopen()，与框架 restartApp() 同路径）：驱动关掉应用，同一数据根新开进程',
    verdict:
      '本产品没有应用内退出控件（页面上无退出/关闭应用的按钮或菜单项）；窗口标题栏由桌面环境合成，WebDriver 点不到；'
      + `Tauri window.close() 被 ACL 拒绝（${tauriClose.outcome}）`,
  }
}

async function tauriWindowCloseOutcome(session) {
  const requested = await session
    .executeSync(
      `window.__verifyClose = null
       try {
         const api = window.__TAURI__ && window.__TAURI__.window
         if (!api || typeof api.getCurrentWindow !== 'function') return 'no-window-api'
         api.getCurrentWindow().close().then(
           () => { window.__verifyClose = 'resolved' },
           (error) => { window.__verifyClose = 'rejected: ' + String(error && error.message ? error.message : error) },
         )
         return 'requested'
       } catch (error) {
         return 'threw: ' + String(error)
       }`,
      [],
    )
    .catch((error) => `threw: ${error.message}`)
  const deadline = Date.now() + 5000
  while (Date.now() < deadline) {
    const outcome = await session.executeSync('return window.__verifyClose || null', []).catch(() => null)
    if (outcome) return { requested, outcome }
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  return { requested, outcome: 'no outcome within 5000ms (window stayed open)' }
}

/**
 * 一个场景目录自己的结论行：这个场景证的是哪一条承诺、命中多少条断言。
 *
 * 整条旅程的 checks.json 在根目录；场景目录里再放一份短结论，读者打开
 * `a-wrong-answer-queued/` 就知道该用哪些证据回答 A，而不用先读根目录。
 */
async function writeScopeVerdict(scope, title, results, scenario) {
  const mine = results.filter((row) => row.scenario === scenario)
  const passed = mine.filter((row) => row.pass).length
  const failed = mine.filter((row) => !row.pass)
  const failedAnywhere = results.filter((row) => !row.pass)
  await scope.writeText(
    'verdict.txt',
    [
      `scenario: ${scope.scenario}`,
      `acceptance: ${title}`,
      `checks: ${passed}/${mine.length} 本场景标记的断言通过；整条旅程 ${results.filter((row) => row.pass).length}/${results.length} 通过`,
      ...failedAnywhere.map((row) => `gap: ${row.name} — ${row.detail}`),
    ].join('\n') + '\n',
  )
}

async function readDiagnostics(runDir) {
  const file = path.join(runDir, 'home/.local/share/com.zhifan.desktop/logs/zhifan-desktop.log')
  try {
    return (await readFile(file, 'utf8')).split('\n').filter(Boolean)
  } catch {
    return []
  }
}

/**
 * 有没有进程还开着本运行的数据根。
 *
 * 一次「关掉再打开」如果是驱动硬停应用，IPC worker 有可能被留成孤儿；那种情况下
 * 第二次读库看到的可能是旧 worker 的 WAL，跨重启的结论就不成立了。这里按
 * `/proc/<pid>/environ` 里出现本次运行目录来判断归属，不按进程名批量认领。
 */
async function processesMentioning(runDir) {
  const found = []
  for (const entry of await readdir('/proc')) {
    if (!/^\d+$/.test(entry)) continue
    if (Number(entry) === process.pid) continue
    let environ = ''
    try {
      environ = await readFile(`/proc/${entry}/environ`, 'utf8')
    } catch {
      continue
    }
    if (!environ.includes(runDir)) continue
    let cmdline = ''
    try {
      cmdline = (await readFile(`/proc/${entry}/cmdline`, 'utf8')).split('\0').join(' ').trim()
    } catch {
      cmdline = 'unknown'
    }
    // 驱动与应用进程本来就把数据根写在环境里；重开后应用进程存在是预期的，
    // 这里要找的是被硬停之后可能留下的 IPC worker（python）——它会占着 WAL，
    // 会让「重开后读到的库」变成旧进程的视图。
    if (!/python/.test(cmdline)) continue
    found.push({ pid: Number(entry), cmdline: cmdline.slice(0, 160) })
  }
  return found
}
