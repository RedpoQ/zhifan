/**
 * F-D03 练习与反馈（桌面）：有来源线程 → 巩固测验视图 → 无 Provider 题包/标准题边界 →
 * 独立检验手动出题 → 查看提示（服务端落库）→ 作答提交 → 回执核对 → 记入笔记（含出处）→ 重启恢复。
 *
 * Provider-free on purpose: does not seed question rows, pack artifacts or any practice
 * state, and asserts `provider_calls` and `answer_attempts` stay 0 throughout.
 *
 * #333 product ruling for the no-Provider boundary: verify only the ungenerated state plus
 * the explicit failure copy. Never write a practice pack behind the user's back to make the
 * journey reachable, and never skip a state to assert success downstream. Concealed steps
 * (pack hint expand/collapse, option selection, judgement + explanation, receipt, and the
 * pack item's 「记入笔记」) need a generated pack, i.e. a Provider (#75); they are listed in
 * `notes`/`skipped` instead of being counted as passing.
 */

import {
  clickByText,
  fillField,
  makeChecker,
  restartApp,
  textOf,
  waitForSelector,
  waitForText,
  waitForUrl,
} from '../lib/act.mjs'
import { createAppSession, copyDiagnostics, repoDataFingerprint } from '../lib/run.mjs'
import { apiGet, waitFor } from '../lib/w3c.mjs'

export const meta = {
  id: 'practice-journey',
  title: '练习与反馈：测验视图 → 题包未生成态与缺模型文案 → 手动出题 → 提示 → 作答回执 → 笔记出处 → 重启恢复',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none (isolated data root, no provider row, no key in env)',
}

const QUIZ_BODY = '[data-testid="workbench-view-body"]'
const UNGENERATED_COPY = '尚未生成本节练习题。'

const CHALLENGE_PROMPT = '间隔复习的最小可行做法里，为什么先定判据再做卡片？'
const CHALLENGE_ANSWER = '只有能被判对错的知识点才值得做成卡片，判据不清的内容先放回资料读完再拆。'

// 无 Provider 环境下走不到的步骤：写清谁缺什么，不计入通过。
const SKIPPED = [
  '题包「查看提示 → 收起提示」：pack.hint 只有生成题包后才有（Provider，#75）',
  '题包选项选择 → 提交 → 判定与解释 → 回执：pack.items 为空，无选项可点',
  '题包单题的「记入笔记」：只有该题有判定结果后才渲染',
  'learning_observations.hint_used：只在题包作答路径写入，本运行 0 行（已用只读 SQL 记为事实）',
]

export default async function run(context) {
  const { state, runDir, evidence, samplePath } = context
  let { session } = context
  const { check, results } = makeChecker(evidence)
  const page = (fragment) => waitForUrl(session, fragment)

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)
  const countsBefore = await evidence.counts('before')

  // ---------------------------------------------------------------- 1. 首页 & 导入资料 → 组织教学 → 开始学习
  const homeUrl = await session.getUrl()
  check('app-url-is-tauri', homeUrl.startsWith('tauri://localhost'), `url=${homeUrl}`)
  await waitForText(session, '今日学习台')
  check('starts-empty', countsBefore.study_threads === 0, `study_threads=${countsBefore.study_threads}`)

  const fileInput = await session.findElement('input[type="file"]')
  await session.sendKeys(fileInput, samplePath)
  const analysisUrl = await page('/analysis/')
  const documentId = analysisUrl.split('/analysis/')[1].split(/[?#]/)[0]
  check('upload-created-document', Boolean(documentId), `documentId=${documentId}`)
  await waitForSelector(session, '[data-unit-list-status="unorganized"] button')

  await clickByText(session, '组织教学', { selector: '[data-unit-list-status="unorganized"] button' })
  await waitForSelector(session, '[data-unit-list-status="ready"]', { timeoutMs: 40000 })
  const units = await apiGet(session, `/api/documents/${documentId}/learning-units`)
  const firstUnit = units.json.units[0]
  check('units-exist', Boolean(firstUnit?.id), `units=${units.json.units.length}`)
  await evidence.writeJson('api-learning-units.json', units.json)

  await clickByText(session, '开始学习')
  const threadUrl = await page('/threads/')
  const threadId = threadUrl.split('/threads/')[1].split(/[?#]/)[0]
  await waitForSelector(session, '[data-testid="workbench-go-quiz"]')

  // ---------------------------------------------------------------- 2. 切到视图 2「巩固测验」
  await session.click(await session.findElement('[data-testid="workbench-go-quiz"]'))
  await waitForSelector(session, '[data-testid="workbench-view-body"][data-view="quiz"]')
  await waitForText(session, '生成本节练习')
  await evidence.proof(session, 'quiz-view-opened', { threadId })

  // ---------------------------------------------------------------- 3. 无 Provider 题包 & 标准题边界
  // 题包区没有 data-testid 容器，未生成态的说明段落也不是可交互节点，所以读整个测验视图的
  // innerText：屏幕上的事实，不经任何状态注入。
  const quizText = async () => textOf(session, await session.findElement(QUIZ_BODY))

  const ungeneratedText = await quizText()
  check(
    'pack-ungenerated-state-copy',
    ungeneratedText.includes(UNGENERATED_COPY),
    `quiz=${JSON.stringify(ungeneratedText.slice(0, 120))}`,
  )
  await evidence.proof(session, 'practice-pack-ungenerated', { threadId })

  await clickByText(session, '生成本节练习', { selector: 'button' })
  const packFailure = await waitForSelector(session, '[data-testid="practice-failure"][data-failure-kind="model"]', {
    timeoutMs: 25000,
    label: 'practice pack model failure guidance',
  })
  const failureText = await textOf(session, packFailure)
  check(
    'practice-pack-requires-provider',
    failureText.includes('还没有可用的模型') && failureText.includes('模型提供商'),
    `failure=${JSON.stringify(failureText.slice(0, 120))}`,
  )
  await evidence.proof(session, 'practice-pack-model-unavailable', { threadId })

  // 出题失败后仍是未生成态：屏幕上没有可作答选项，也没有能点「记入笔记」的判定区。
  const afterFailureText = await quizText()
  check(
    'pack-stays-ungenerated-after-failure',
    afterFailureText.includes(UNGENERATED_COPY) &&
      !afterFailureText.includes('参考答案') &&
      !afterFailureText.includes('记入笔记'),
    `quiz=${JSON.stringify(afterFailureText.slice(0, 160))}`,
  )
  await evidence.proof(session, 'practice-pack-still-ungenerated', { threadId })

  const countsAfterPackAttempt = await evidence.counts('after-pack-attempt')
  check('pack-attempt-no-provider-call', countsAfterPackAttempt.provider_calls === 0, `provider_calls=${countsAfterPackAttempt.provider_calls}`)
  check(
    'pack-attempt-writes-no-attempt',
    countsAfterPackAttempt.answer_attempts === 0,
    `answer_attempts=${countsAfterPackAttempt.answer_attempts}`,
  )
  // 题包与题目不落库，所以「没静默造数据」的可核对事实是：没有任何作答投影被写入。
  const observations = await evidence.db(
    'learning-observations',
    'SELECT id, resource_kind, resource_id, method, hint_used, body FROM learning_observations',
  )
  check(
    'pack-attempt-writes-no-learning-observation',
    observations.length === 0,
    `learning_observations=${observations.length}`,
  )

  await clickByText(session, '用本单元标准题检验', { selector: 'button' })
  await waitForText(session, '本单元暂时没有可绑定的标准题')
  await clickByText(session, '用本单元标准题检验', { selector: 'button' })

  // ---------------------------------------------------------------- 4. 独立检验手动出题 + 提示 + 提交作答
  await clickByText(session, '手动出题继续', { selector: '[aria-label="独立检验与复查"] button' })
  await waitForSelector(session, '#manual-challenge-prompt')
  await fillField(session, '#manual-challenge-prompt', CHALLENGE_PROMPT)
  await clickByText(session, '启动手动演练题', { selector: '[aria-label="独立检验与复查"] button' })
  await waitForText(session, '查看提示（会记入记录）')
  await evidence.proof(session, 'manual-challenge-started', { threadId })

  await clickByText(session, '查看提示（会记入记录）', { selector: '[aria-label="独立检验与复查"] button' })
  await waitForText(session, '再看一条提示')
  const challengeAfterHintText = await textOf(session, await session.findElement('[aria-label="独立检验与复查"]'))
  check(
    'challenge-hint-visible-on-screen',
    challengeAfterHintText.includes('已记录提示（1）') && challengeAfterHintText.includes('提示 1：'),
    `challenge=${JSON.stringify(challengeAfterHintText.slice(0, 120))}`,
  )
  await evidence.proof(session, 'challenge-hint-recorded', { threadId })

  await fillField(session, '#challenge-answer-input', CHALLENGE_ANSWER)
  await clickByText(session, '保存本次作答', { selector: '[aria-label="独立检验与复查"] button' })
  await waitForText(session, '作答已保存', { timeoutMs: 25000 })
  const challengeAfterSubmitText = await textOf(session, await session.findElement('[aria-label="独立检验与复查"]'))
  check(
    'challenge-facts-rendered-on-screen',
    challengeAfterSubmitText.includes('作答前查看了提示') && challengeAfterSubmitText.includes('未自动判定'),
    `facts=${JSON.stringify(challengeAfterSubmitText.slice(0, 160))}`,
  )
  await evidence.proof(session, 'challenge-submitted', { threadId })

  // 尝试请求 AI 点评：无 Provider 时必须显式失败且不调用模型
  await clickByText(session, '生成 AI 点评', { selector: '[aria-label="独立检验与复查"] button' })
  const feedbackAlert = await waitFor(async () => {
    const alerts = await session.findElements('[aria-label="独立检验与复查"] [role="alert"]')
    for (const alert of alerts) {
      const text = await textOf(session, alert)
      if (text) return text
    }
    return null
  }, { timeoutMs: 25000, label: 'challenge feedback refusal alert' })
  check('challenge-feedback-refused-without-provider', Boolean(feedbackAlert), `alert=${JSON.stringify(feedbackAlert.slice(0, 80))}`)
  await evidence.proof(session, 'challenge-feedback-no-provider', { threadId })

  // ---------------------------------------------------------------- 5. 服务端事实核对（API + 只读 SQLite）
  const threadAfterChallenge = await apiGet(session, `/api/study-threads/${threadId}`)
  await evidence.writeJson('api-thread-after-challenge.json', threadAfterChallenge.json)
  const latestSubmission = threadAfterChallenge.json.latestSubmission
  check(
    'submission-records-hint-used-and-answer',
    Boolean(latestSubmission?.response?.id) &&
      latestSubmission.hintUsed === true &&
      latestSubmission.hints?.length === 1 &&
      latestSubmission.response.body.includes('只有能被判对错的知识点') &&
      latestSubmission.formalJudgement?.reason === 'no_frozen_rubric',
    `hintUsed=${latestSubmission?.hintUsed} reason=${latestSubmission?.formalJudgement?.reason}`,
  )

  const dbHints = await evidence.db(
    'challenge-hints',
    'SELECT id, session_id, prompt_id, level, body FROM review_session_hints',
  )
  check('db-hint-persisted', dbHints.length >= 1, `hints=${dbHints.length}`)

  const dbResponses = await evidence.db(
    'challenge-responses',
    'SELECT id, session_id, prompt_id, body, hint_used FROM review_session_responses',
  )
  check(
    'db-response-persisted-with-hint-used',
    dbResponses.some((row) => row.hint_used === 1 && row.body.includes('只有能被判对错的知识点')),
    `responses=${JSON.stringify(dbResponses)}`,
  )

  const dbCheckpoints = await evidence.db(
    'challenge-checkpoints',
    "SELECT id, entry_kind, response_id FROM study_thread_checkpoints WHERE entry_kind = 'challenge_result'",
  )
  check(
    'db-checkpoint-links-response',
    dbCheckpoints.some((row) => row.response_id === latestSubmission.response.id),
    `checkpoints=${JSON.stringify(dbCheckpoints)}`,
  )

  // ---------------------------------------------------------------- 6. 记入笔记（含来源出处）→ 重启恢复核对
  await session.click(await waitForSelector(session, '[data-testid="workbench-view-pitfall"]'))
  await waitForSelector(session, '[aria-label="坑点笔记正文"]')
  const noteWithSource = `【练习复盘 · ${firstUnit.title}】${CHALLENGE_PROMPT}\n要点：${CHALLENGE_ANSWER}`
  await fillField(session, '[aria-label="坑点笔记正文"]', noteWithSource)
  await waitForText(session, '已自动保存', { timeoutMs: 25000 })
  await evidence.proof(session, 'pitfall-note-saved', { threadId })

  const revisions = await evidence.db(
    'note-revisions',
    'SELECT note_id, revision, body_markdown FROM note_revisions ORDER BY revision',
  )
  check(
    'note-contains-source-and-takeaway',
    revisions.length > 0 &&
      revisions.at(-1).body_markdown.includes('【练习复盘') &&
      revisions.at(-1).body_markdown.includes(firstUnit.title),
    `revision=${revisions.at(-1)?.revision}`,
  )

  const restarted = await restartApp({
    session,
    port: state.port,
    runDir,
    createAppSession,
  })
  session = restarted.session
  context.session = session

  const resumeLink = await waitForSelector(
    session,
    `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`,
    { label: 'continue card entry' },
  )
  await session.click(resumeLink)
  await page(`/threads/${threadId}`)

  await session.click(await waitForSelector(session, '[data-testid="workbench-view-quiz"]'))
  await waitForText(session, '作答已保存', { timeoutMs: 20000 })
  const resumedQuizText = await textOf(session, await session.findElement('[aria-label="独立检验与复查"]'))
  check('resumed-quiz-keeps-hint-status', resumedQuizText.includes('作答前查看了提示'), `quiz=${JSON.stringify(resumedQuizText.slice(0, 120))}`)

  await session.click(await waitForSelector(session, '[data-testid="workbench-view-pitfall"]'))
  const noteInput = await waitForSelector(session, '[aria-label="坑点笔记正文"]')
  const restoredNote = await session.property(noteInput, 'value')
  check(
    'restored-note-keeps-source-provenance',
    restoredNote.includes(firstUnit.title) && restoredNote.includes('只有能被判对错的知识点'),
    `restored=${JSON.stringify(restoredNote.slice(0, 80))}`,
  )
  await evidence.proof(session, 'practice-restored-after-restart', { threadId })

  // ---------------------------------------------------------------- 7. 隔离收尾
  const repoDataAfter = await repoDataFingerprint()
  await evidence.writeJson('repo-data-after.json', repoDataAfter)
  check(
    'repo-data-untouched',
    repoDataAfter.digest === repoDataBefore.digest,
    `before=${repoDataBefore.digest.slice(0, 12)} after=${repoDataAfter.digest.slice(0, 12)}`,
  )

  const countsAfter = await evidence.counts('after')
  check('no-provider-calls-in-run', countsAfter.provider_calls === 0, `provider_calls=${countsAfter.provider_calls}`)
  await copyDiagnostics(runDir, evidence.dir)
  await evidence.writeJson('checks.json', results)

  return {
    notes: [
      `documentId=${documentId}`,
      `threadId=${threadId}`,
      `unit=${firstUnit.title}`,
      `responseId=${latestSubmission.response.id}`,
      `proofs=${evidence.proofs.length}`,
      'model: none (provider_calls=0); 题包未生成态与明确失败文案已验，题包内容 NOT RUN',
      ...SKIPPED.map((item) => `NOT RUN: ${item}`),
    ],
    skipped: SKIPPED,
    facts: { documentId, threadId, unitId: firstUnit.id, responseId: latestSubmission.response.id },
  }
}
