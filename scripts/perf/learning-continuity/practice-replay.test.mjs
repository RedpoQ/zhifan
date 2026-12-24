// Deterministic cases for replaying a practice-pack probe snapshot (#1244).
//
// The report keeps the preview, the draft input and the formal answerable
// question apart, and computes every stage from the page's own sample clock.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildPracticeReport,
  pickPracticeActivation,
  summarisePracticeReports,
} from './practice-replay.mjs'

const viewport = { width: 1440, height: 900 }
const inView = { top: 240, bottom: 360, left: 40, right: 900, width: 860, height: 120 }
const visibleStyle = { display: 'block', visibility: 'visible', opacity: '1' }

function emptyFormal(overrides = {}) {
  return {
    packBodyPresent: false,
    activeItemPresent: false,
    kindHint: null,
    promptText: '',
    options: [],
    textarea: null,
    submit: { present: false, enabled: false, label: '' },
    verdict: {
      present: false,
      tone: null,
      text: '',
      pendingJudgement: false,
      notJudged: false,
      reviewReceipt: false,
    },
    hint: { shown: false, expanded: false },
    failure: { present: false, kind: null, text: '', modelReason: null, retryAvailable: false },
    submitFailure: { present: false, text: '', modelReason: null },
    cancel: { available: false, requested: false, failed: false, failureText: '' },
    modelBlocked: { present: false, reason: null },
    ...overrides,
  }
}

function formalChoice(overrides = {}) {
  return emptyFormal({
    packBodyPresent: true,
    activeItemPresent: true,
    kindHint: 'multiple_choice',
    promptText: '比较中点后应保留哪一半区间？（可多选）',
    options: [
      { key: 'A', label: '保留包含目标的一半', disabled: false, pressed: false },
      { key: 'B', label: '每次比较后区间减半', disabled: false, pressed: false },
      { key: 'C', label: '保留不包含目标的一半', disabled: false, pressed: false },
    ],
    submit: { present: true, enabled: false, label: '提交答案' },
    ...overrides,
  })
}

function previewFacts(overrides = {}) {
  return {
    present: true,
    prompt: '比较中点后应保留哪一半区间？',
    options: ['保留包含目标的一半', '保留不包含目标的一半'],
    controlCount: 0,
    identityPresent: false,
    style: visibleStyle,
    rect: inView,
    viewport,
    topmost: true,
    text: '比较中点后应保留哪一半区间？ 保留包含目标的一半 保留不包含目标的一半',
    ...overrides,
  }
}

function scene(overrides = {}) {
  return {
    view: 'quiz',
    panePresent: true,
    generating: false,
    regenerating: false,
    cancelRequested: false,
    preview: previewFacts({ present: false, prompt: '', options: [], text: '' }),
    formal: emptyFormal(),
    text: '',
    ...overrides,
  }
}

function frame(tMs, sceneOverrides = {}) {
  return { tMs, facts: { practiceScene: scene(sceneOverrides) } }
}

const GEN = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 1000,
  practiceGenerate: true,
  practiceGenerateKind: 'generate',
  practiceOption: false,
  optionKey: null,
  practiceSubmit: false,
  practiceCancel: false,
  practiceHint: false,
}
const OPTION = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 2050,
  practiceGenerate: false,
  practiceGenerateKind: null,
  practiceOption: true,
  optionKey: 'A',
  practiceSubmit: false,
  practiceCancel: false,
  practiceHint: false,
}
const SUBMIT = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 2300,
  practiceGenerate: false,
  practiceGenerateKind: null,
  practiceOption: false,
  optionKey: null,
  practiceSubmit: true,
  practiceCancel: false,
  practiceHint: false,
}
const CANCEL = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 1700,
  practiceGenerate: false,
  practiceGenerateKind: null,
  practiceOption: false,
  optionKey: null,
  practiceSubmit: false,
  practiceCancel: true,
  practiceHint: false,
}

const READBACK = {
  atMs: 2800,
  source: 'GET /api/study-threads/thread-1/practice-pack',
  status: 200,
  packId: 'pack-new',
  itemId: 'item-1',
  questionId: 'question-1',
  submissionsCount: 1,
  uniqueFormalRecord: true,
  identityMatches: true,
  assistanceMatches: true,
  verified: true,
}

function pickedFormal() {
  const formal = formalChoice()
  formal.options[0].pressed = true
  formal.options[1].pressed = true
  formal.submit = { present: true, enabled: true, label: '提交答案' }
  return formal
}

function answeredFormal() {
  const formal = formalChoice({
    verdict: {
      present: true,
      tone: 'correct',
      text: '回答正确 每次比较后区间减半。',
      pendingJudgement: false,
      notJudged: false,
      reviewReceipt: false,
    },
    submit: { present: false, enabled: false, label: '' },
  })
  return formal
}

test('a full practice journey times each stage from the trusted generate press', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(0),
      frame(1000, { generating: true }),
      frame(1500, { generating: true, preview: previewFacts() }),
      frame(2000, { formal: formalChoice() }),
      frame(2200, { formal: pickedFormal() }),
      frame(2500, { formal: answeredFormal() }),
    ],
    activations: [GEN, OPTION, SUBMIT],
    meta: { readback: READBACK },
  }
  const report = buildPracticeReport({
    snapshot,
    forbiddenTexts: ['每次比较后区间减半。'],
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.activation.atMs, 1000)
  assert.equal(report.submitPress.atMs, 2300)
  assert.equal(report.stages.thinkable.observed, true)
  assert.equal(report.stages.thinkable.sinceActivationMs, 500)
  assert.equal(report.stages.inputtable.sinceActivationMs, 1000)
  assert.equal(report.stages.formallyAnswerable.sinceActivationMs, 1200)
  assert.equal(report.stages.submitReceipt.sinceActivationMs, 1500)
  assert.equal(report.stages.submitReceipt.sinceSubmitPressMs, 200)
  assert.equal(report.stages.readback.observed, true)
  assert.equal(report.stages.readback.sinceActivationMs, 1800)
  assert.equal(report.stages.readback.sinceReceiptMs, 300)
  assert.deepEqual(report.missingStages, [])
  assert.equal(report.practice.previewCount, 1)
  assert.equal(report.practice.previewWithdrawn, true)
  assert.deepEqual(report.practice.answerLeaksBeforeReceipt, [])
  assert.equal(report.account.task.totalMs, 1200)
  assert.equal(report.account.workbench.totalMs, 1000)
  assert.equal(report.account.driverIdleMs, 1000)
  assert.equal(report.account.driverInputMs, 50)
  assert.equal(report.diagnostics.readbackVerified, true)
  assert.equal(report.terminal.kind, 'submitted')
})

test('a preview-only run never counts as inputtable or formally answerable', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000, { generating: true }),
      frame(1500, { generating: true, preview: previewFacts() }),
      frame(2500, { generating: true, preview: previewFacts() }),
    ],
    activations: [GEN],
  }
  const report = buildPracticeReport({ snapshot, deadlineMs: 2500 })
  assert.equal(report.stages.thinkable.observed, true)
  assert.equal(report.stages.inputtable.observed, false)
  assert.equal(report.stages.formallyAnswerable.observed, false)
  assert.equal(report.stages.submitReceipt.observed, false)
  assert.equal(report.stages.readback.observed, false)
  assert.deepEqual(
    report.missingStages.map((item) => item.stage),
    ['inputtable', 'formallyAnswerable', 'submitReceipt', 'readback'],
  )
  assert.equal(report.missingStages[0].reason, 'not-inputtable')
  assert.equal(report.outcome.kind, 'TIMEOUT')
  assert.equal(report.account.task.open, true)
  assert.equal(report.account.task.byCause['practice-preview-readonly'], 1000)
})

test('a model block is marked on every missing stage and never pretends to be answerable', () => {
  const modelBlocked = emptyFormal({
    failure: {
      present: true,
      kind: 'model',
      text: '还没有可用的模型',
      modelReason: 'no_profile',
      retryAvailable: false,
    },
  })
  const snapshot = {
    installedAt: 0,
    frames: [frame(1000), frame(1200, { formal: modelBlocked })],
    activations: [{ ...GEN, atMs: 1000 }],
  }
  const report = buildPracticeReport({ snapshot, deadlineMs: 2000 })
  assert.equal(report.terminal.kind, 'model-blocked')
  assert.equal(report.terminal.modelReason, 'no_profile')
  assert.equal(report.stages.thinkable.observed, false)
  assert.equal(report.missingStages[0].reason, 'model-blocked:no_profile')
  assert.equal(report.account.task.byCause['model-blocked:no_profile'], 800)
})

test('a page error is FAILED and keeps the partial blocking account', () => {
  const snapshot = {
    installedAt: 0,
    frames: [frame(1000, { generating: true }), frame(1600, { generating: true })],
    activations: [{ ...GEN, atMs: 1000 }],
  }
  const report = buildPracticeReport({
    snapshot,
    deadlineMs: 1600,
    pageErrors: ['boom'],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'page-error')
  assert.equal(report.account.task.totalMs, 600)
})

test('a driver journey error fails the run and keeps the observed stages', () => {
  const report = buildPracticeReport({
    snapshot: {
      installedAt: 0,
      frames: [
        frame(1000, { generating: true }),
        frame(1500, { generating: true, preview: previewFacts() }),
      ],
      activations: [GEN],
    },
    deadlineMs: 1800,
    journeyError: { kind: 'formal-question-not-inputtable', message: 'never enabled' },
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'formal-question-not-inputtable')
  assert.equal(report.stages.thinkable.observed, true)
  assert.deepEqual(report.missingStages.map((item) => item.stage), [
    'inputtable',
    'formallyAnswerable',
    'submitReceipt',
    'readback',
  ])
  assert.equal(report.diagnostics.journeyError.kind, 'formal-question-not-inputtable')
})

test('a forbidden answer or explanation before the receipt fails the run', () => {
  const leakFrame = frame(1600, {
    generating: true,
    preview: previewFacts({ text: '每次比较后区间减半。' }),
  })
  const report = buildPracticeReport({
    snapshot: {
      installedAt: 0,
      frames: [frame(1000, { generating: true }), leakFrame],
      activations: [{ ...GEN, atMs: 1000 }],
    },
    forbiddenTexts: ['每次比较后区间减半。'],
    deadlineMs: 1600,
  })
  assert.deepEqual(report.practice.answerLeaksBeforeReceipt, ['每次比较后区间减半。'])
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'answer-leak')
})

test('answer text after the receipt is allowed because it is the receipt explanation', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000, { generating: true }),
      frame(2000, { formal: formalChoice() }),
      frame(2200, { formal: pickedFormal() }),
      frame(2500, { formal: answeredFormal(), text: '回答正确 每次比较后区间减半。' }),
    ],
    activations: [GEN, OPTION, SUBMIT],
    meta: { readback: READBACK },
  }
  const report = buildPracticeReport({
    snapshot,
    forbiddenTexts: ['每次比较后区间减半。'],
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.deepEqual(report.practice.answerLeaksBeforeReceipt, [])
})

test('an unexpected app write fails the run instead of looking satisfied', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000, { generating: true }),
      frame(1500, { formal: formalChoice() }),
      frame(1700, { formal: pickedFormal() }),
      frame(2000, { formal: answeredFormal() }),
    ],
    activations: [GEN, OPTION, { ...SUBMIT, atMs: 1800 }],
    meta: { readback: { ...READBACK, atMs: 2300 } },
  }
  const report = buildPracticeReport({
    snapshot,
    apiRequests: [
      { method: 'POST', path: '/api/study-threads/thread-1/practice-pack/sessions' },
      { method: 'POST', path: '/api/study-threads/thread-1/practice-pack/items/item-1/submit' },
      { method: 'POST', path: '/api/study-threads/thread-1/practice-pack/hint-exposure' },
    ],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'unexpected-app-write')
})

test('a pre-existing old pack is not counted as the new stage until generation observed', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000, { formal: pickedFormal() }),
      frame(1100, { generating: true, preview: previewFacts() }),
      frame(1400, {
        generating: false,
        formal: formalChoice({
          failure: {
            present: true,
            kind: 'generation',
            text: '模型出题失败',
            modelReason: null,
            retryAvailable: true,
          },
        }),
      }),
      frame(1700, { formal: pickedFormal() }),
    ],
    activations: [{ ...GEN, atMs: 1000, practiceGenerateKind: 'regenerate' }],
    meta: { readback: { ...READBACK, atMs: 2200, packId: 'pack-old' } },
  }
  const report = buildPracticeReport({
    snapshot,
    preExistingPack: true,
    deadlineMs: 2200,
  })
  assert.equal(report.stages.thinkable.sinceActivationMs, 100)
  assert.equal(report.stages.formallyAnswerable.sinceActivationMs, 700)
  assert.equal(report.stages.formallyAnswerable.atMs, 1700)
  assert.equal(report.account.driverInputMs, null)
})

test('a rule retry records both preview prompts and the reset between them', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000, { generating: true }),
      frame(1200, {
        generating: true,
        preview: previewFacts({
          prompt: '被拒绝的第一版题面',
          options: ['甲', '乙'],
          text: '被拒绝的第一版题面 甲 乙',
        }),
      }),
      frame(1500, { generating: true }),
      frame(1900, {
        generating: true,
        preview: previewFacts({
          prompt: '重试后的题面',
          options: ['保留包含目标的一半', '保留不包含目标的一半'],
          text: '重试后的题面 保留包含目标的一半 保留不包含目标的一半',
        }),
      }),
      frame(2300, { formal: formalChoice() }),
    ],
    activations: [GEN],
  }
  const report = buildPracticeReport({ snapshot, deadlineMs: 2300 })
  assert.deepEqual(report.practice.previewPrompts, ['被拒绝的第一版题面', '重试后的题面'])
  assert.equal(report.practice.previewCount, 2)
  assert.equal(report.practice.previewResetObserved, true)
  assert.equal(report.practice.previewWithdrawn, true)
})

test('a cancelled session reports the cancel press and the restored old pack', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      frame(1000),
      frame(1200, { generating: true, regenerating: true, preview: previewFacts() }),
      frame(1800, { formal: pickedFormal(), text: '' }),
      frame(2000, { formal: pickedFormal() }),
    ],
    activations: [{ ...GEN, atMs: 1000, practiceGenerateKind: 'regenerate' }, CANCEL],
    meta: {
      session: { state: 'cancelled', errorCode: 'RUN_CANCELLED' },
      readback: { ...READBACK, atMs: 2400, packId: 'pack-old' },
    },
  }
  const report = buildPracticeReport({
    snapshot,
    preExistingPack: true,
    deadlineMs: 2400,
  })
  assert.equal(report.terminal.kind, 'cancelled')
  assert.equal(report.cancelPress.atMs, 1700)
  assert.equal(report.practice.previewWithdrawn, true)
  assert.equal(report.stages.inputtable.observed, true)
  assert.equal(report.stages.formallyAnswerable.atMs, 1800)
})

test('pickPracticeActivation ignores synthetic presses and picks the submit press', () => {
  const synthetic = { ...GEN, isTrusted: false, atMs: 10 }
  assert.equal(pickPracticeActivation([synthetic, GEN], 'generate').atMs, 1000)
  assert.equal(pickPracticeActivation([GEN, OPTION, SUBMIT], 'submit').atMs, 2300)
  assert.equal(pickPracticeActivation([GEN], 'submit'), null)
  assert.equal(pickPracticeActivation([synthetic], 'generate'), null)
})

test('the summary refuses a performance claim when any run did not settle', () => {
  const ok = buildPracticeReport({
    snapshot: {
      installedAt: 0,
      frames: [
        frame(1000, { generating: true }),
        frame(1500, { formal: formalChoice() }),
        frame(1700, { formal: pickedFormal() }),
        frame(2000, { formal: answeredFormal() }),
      ],
      activations: [GEN, OPTION, { ...SUBMIT, atMs: 1800 }],
      meta: { readback: { ...READBACK, atMs: 2300 } },
    },
  })
  const blocked = buildPracticeReport({
    snapshot: {
      installedAt: 0,
      frames: [frame(1000, { generating: true }), frame(1500, { generating: true })],
      activations: [GEN],
    },
    deadlineMs: 1500,
  })
  const summary = summarisePracticeReports([ok, blocked])
  assert.equal(summary.runs, 2)
  assert.equal(summary.byOutcome.SATISFIED, 1)
  assert.equal(summary.byOutcome.TIMEOUT, 1)
  assert.equal(summary.performanceClaim, false)
  assert.deepEqual(summary.missingStages.map((item) => item.stage), [
    'thinkable',
    'inputtable',
    'formallyAnswerable',
    'submitReceipt',
    'readback',
  ])
})
