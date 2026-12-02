/**
 * F-D02 自由探索旅程（桌面）：一句问题 → 能力目标 → 仪器被拒 → 可执行仪器 → 证据账本。
 *
 * No material, no provider. The journey proves the desktop path for the
 * learning-semantics loop that does not need a model: the objective is sealed,
 * an unexecutable criterion is refused with a reason code, a precise criterion
 * produces one instrument, and two answers land in the evidence ledger.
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
import { createAppSession, copyDiagnostics } from '../lib/run.mjs'
import { apiGet } from '../lib/w3c.mjs'

export const meta = {
  id: 'free-journey',
  title: '自由探索：问题 → 能力目标 → 仪器 → 证据账本（无资料、无模型）',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none; asserts provider_calls and documents stay 0',
}

// Frozen on purpose: the correct answer repeats the criterion, the wrong one is unrelated.
const PRECISE = '三个必要条件：定义域、对应法则、值域。'
const WRONG = '这是与冻结判据无关的一句话。'
// Two parallel criteria cannot be judged by one instrument: that is the deterministic refusal.
const PARALLEL = '另一个与第一条并列的判据。'

export default async function run(context) {
  const { state, runDir, evidence } = context
  let { session } = context
  const { check, results } = makeChecker(evidence)
  const countsBefore = await evidence.counts('before')

  // ------------------------------------------------------- 1. 一句问题开一条线程
  await waitForText(session, '今日学习台')
  // The quick-start field is labelled by a `sr-only` <label>, so its id is the handle.
  await fillField(session, '#today-topic-input', '我想弄懂函数定义的三个必要条件')
  await clickByText(session, '开始学习', { selector: '[data-testid="today-quick-start"] button' })
  await waitForUrl(session, '/threads/')
  const threadId = (await session.getUrl()).split('/threads/')[1].split(/[?#]/)[0]
  await evidence.proof(session, 'free-thread-opened', { threadId })

  const thread = await apiGet(session, `/api/study-threads/${threadId}`)
  check('thread-has-no-source', thread.json.thread.sourceRef === null, `sourceRef=${JSON.stringify(thread.json.thread.sourceRef)}`)
  check(
    'thread-has-no-objective-yet',
    thread.json.thread.objectiveVersionId === null,
    `objectiveVersionId=${thread.json.thread.objectiveVersionId}`,
  )

  // ------------------------------------------------------- 2. 巩固测验视图内的能力目标
  const quizTab = await waitForSelector(session, '[data-testid="workbench-view-quiz"]')
  await session.click(quizTab)
  await waitForSelector(session, '[data-testid="thread-objective-section"]', { label: 'objective section' })
  await evidence.proof(session, 'objective-section')

  // ------------------------------------------------------- 3. 密封一个判据不可执行的目标
  await fillField(session, '#objective-action', '回忆并写出')
  await fillField(session, '#objective-content', '函数定义的另外两个必要条件')
  await fillField(session, '#objective-criterion-1', PRECISE)
  await clickTestId(session, 'objective-add-criterion')
  await waitForSelector(session, '#objective-criterion-2', { label: 'second criterion' })
  await fillField(session, '#objective-criterion-2', PARALLEL)
  await clickTestId(session, 'objective-seal')
  const refusedVersionId = await versionId(session)
  check('parallel-criteria-objective-sealed', Boolean(refusedVersionId), `version=${refusedVersionId}`)
  await evidence.proof(session, 'unexecutable-objective-sealed', { version: refusedVersionId })

  // ------------------------------------------------------- 4. 仪器被拒，界面给出理由码
  await clickTestId(session, 'objective-instrument-generate')
  const refusal = await waitForSelector(session, '[data-testid="objective-instrument-refusal"]', {
    timeoutMs: 30000,
    label: 'instrument refusal',
  })
  const refusalCode = await session.getAttribute(refusal, 'data-objective-instrument-code')
  check('refusal-code', refusalCode === 'no_executable_instrument', `code=${refusalCode}`)
  const refusalText = await textOf(session, refusal)
  check('refusal-explained-on-screen', refusalText.includes('no_executable_instrument'), `text=${JSON.stringify(refusalText.slice(0, 80))}`)
  await evidence.proof(session, 'instrument-refused', { code: refusalCode })

  const claim = await apiGet(session, `/api/objectives/${refusedVersionId}/claim-profile`)
  await evidence.writeJson('api-claim-profile-refused.json', claim.json)
  check(
    'refusal-is-recorded-in-claim-profile',
    JSON.stringify(claim.json).includes('no_executable_instrument'),
    `claim=${JSON.stringify(claim.json).slice(0, 120)}`,
  )
  const countsAfterRefusal = await evidence.counts('after-refusal')
  check(
    'no-model-and-no-material',
    countsAfterRefusal.provider_calls === 0 &&
      countsAfterRefusal.documents === countsBefore.documents &&
      countsAfterRefusal.learning_units === countsBefore.learning_units,
    `provider_calls=${countsAfterRefusal.provider_calls} documents=${countsAfterRefusal.documents} units=${countsAfterRefusal.learning_units}`,
  )

  // ------------------------------------------------------- 5. 换一个可执行的目标
  await clickTestId(session, 'objective-replace')
  await waitForSelector(session, '#objective-criterion-1')
  await fillField(session, '#objective-action', '回忆并写出')
  await fillField(session, '#objective-content', '函数定义的三个必要条件')
  // The form keeps the previous criterion rows; a user deletes the extra one.
  const extraCriteria = await session.findElements('[aria-label^="删除判据文本"]')
  for (let index = extraCriteria.length; index > 1; index -= 1) {
    await session.click(await session.findElement(`[aria-label="删除判据文本 ${index}"]`))
  }
  await fillField(session, '#objective-criterion-1', PRECISE)
  await clickTestId(session, 'objective-seal')
  const sealedVersionId = await versionId(session)
  check('precise-objective-sealed', Boolean(sealedVersionId) && sealedVersionId !== refusedVersionId, `version=${sealedVersionId}`)

  const objective = await apiGet(session, `/api/objectives/${sealedVersionId}`)
  await evidence.writeJson('api-objective.json', objective.json)
  check(
    'objective-is-groundless',
    JSON.stringify(objective.json).includes('no_material'),
    `grounding=${JSON.stringify(objective.json.grounding ?? objective.json).slice(0, 120)}`,
  )
  await evidence.proof(session, 'precise-objective-sealed', { version: sealedVersionId })

  // ------------------------------------------------------- 6. 真实仪器 + 对错各一次
  const before = await evidence.counts('before-answers')
  await clickTestId(session, 'objective-instrument-generate')
  await waitForSelector(session, '[data-testid="objective-instrument-stem"]', { timeoutMs: 30000, label: 'instrument stem' })
  await evidence.proof(session, 'instrument-generated', { version: sealedVersionId })

  await answer(session, WRONG)
  await waitUntilCount(session, '[data-testid="objective-evidence-record"]', 1)
  await answer(session, PRECISE)
  await waitUntilCount(session, '[data-testid="objective-evidence-record"]', 2)

  const contributions = await contributionsOf(session)
  await evidence.writeJson('evidence-contributions.json', contributions)
  check(
    'ledger-holds-both-answers',
    contributions.length === 2 && contributions.includes('supporting') && contributions.includes('counter'),
    `contributions=${JSON.stringify(contributions)}`,
  )
  await evidence.proof(session, 'evidence-ledger', { contributions })

  const after = await evidence.counts('after-answers')
  check(
    'answers-are-persisted',
    after.answer_attempts > before.answer_attempts,
    `answer_attempts ${before.answer_attempts} -> ${after.answer_attempts}`,
  )
  check('still-no-model-calls', after.provider_calls === 0, `provider_calls=${after.provider_calls}`)

  // ------------------------------------------------------- 7. 重启后从正常入口回到同一版本
  const restarted = await restartApp({ session, port: state.port, runDir, createAppSession })
  session = restarted.session
  context.session = session
  await waitForSelector(session, '[data-testid="today-continue-list"]', { label: 'continue card' })
  const link = await waitForSelector(session, `[data-testid="today-continue-list"] a[href="/threads/${threadId}"]`, {
    label: 'thread entry',
  })
  await session.click(link)
  await waitForUrl(session, `/threads/${threadId}`)
  const quizAgain = await waitForSelector(session, '[data-testid="workbench-view-quiz"]')
  await session.click(quizAgain)
  await waitForSelector(session, '[data-testid="thread-objective-section"]')
  await waitUntilCount(session, '[data-testid="objective-evidence-record"]', 2)
  const resumedVersion = await versionId(session)
  check('restart-resumes-last-sealed-version', resumedVersion === sealedVersionId, `before=${sealedVersionId} after=${resumedVersion}`)
  const resumedContributions = await contributionsOf(session)
  check(
    'restart-keeps-the-ledger',
    JSON.stringify(resumedContributions.sort()) === JSON.stringify([...contributions].sort()),
    `contributions=${JSON.stringify(resumedContributions)}`,
  )
  await evidence.proof(session, 'resumed-after-restart', { version: resumedVersion })

  await copyDiagnostics(runDir, evidence.dir)
  await evidence.writeJson('checks.json', results)

  return {
    notes: [
      `threadId=${threadId}`,
      `refusedVersion=${refusedVersionId}`,
      `sealedVersion=${sealedVersionId}`,
      `proofs=${evidence.proofs.length}`,
      'model: none (asserted provider_calls stays 0)',
    ],
    facts: { threadId, refusedVersionId, sealedVersionId },
  }
}

async function clickTestId(session, testId) {
  const element = await waitForSelector(session, `[data-testid="${testId}"]`)
  await session.click(element)
}

async function versionId(session) {
  const section = await waitForSelector(session, '[data-testid="thread-objective-section"]')
  return session.getAttribute(section, 'data-objective-version-id')
}

async function answer(session, text) {
  const input = await waitForSelector(session, '[data-testid="objective-answer-input"]')
  await session.clear(input)
  await session.sendKeys(input, text)
  const submit = await session.findElement('[data-testid="objective-answer-submit"]')
  await session.click(submit)
  await waitForSelector(session, '[data-testid="objective-answer-receipt"]', { timeoutMs: 30000, label: 'answer receipt' })
}

async function waitUntilCount(session, css, expected) {
  await waitForSelector(session, css, { timeoutMs: 30000, label: `${css} x${expected}` })
  const deadline = Date.now() + 30000
  while (Date.now() < deadline) {
    const elements = await session.findElements(css)
    if (elements.length === expected) return elements
    await new Promise((resolve) => setTimeout(resolve, 200))
  }
  const elements = await session.findElements(css)
  throw new Error(`expected ${expected} of ${css}, found ${elements.length}`)
}

async function contributionsOf(session) {
  const records = await session.findElements('[data-testid="objective-evidence-record"]')
  const values = []
  for (const record of records) {
    values.push(await session.getAttribute(record, 'data-contribution'))
  }
  return values
}
