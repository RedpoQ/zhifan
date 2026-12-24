// Deterministic cases for the practice-pack observation semantics (#1244).
//
// The preview, the editable draft and the formal answerable question are three
// different facts. These cases pin that a read-only preview never becomes
// "answerable" and that a question becomes formally answerable only when the
// formal pack is rendered and its own submit action is usable.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  describePracticePreview,
  evaluatePracticeScene,
} from './practice-observe.mjs'

const viewport = { width: 1440, height: 900 }
const inView = { top: 240, bottom: 360, left: 40, right: 900, width: 860, height: 120 }
const visibleStyle = { display: 'block', visibility: 'visible', opacity: '1' }

function preview(overrides = {}) {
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
    preview: {
      present: false,
      prompt: '',
      options: [],
      controlCount: 0,
      identityPresent: false,
      style: visibleStyle,
      rect: inView,
      viewport,
      topmost: true,
      text: '',
    },
    formal: {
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
    },
    text: '',
    ...overrides,
  }
}

function formalChoice(overrides = {}) {
  return {
    packBodyPresent: true,
    activeItemPresent: true,
    kindHint: 'multiple_choice',
    promptText: '比较中点后应保留哪一半区间？（可多选）',
    options: [
      { key: 'A', label: '保留包含目标的一半', disabled: false, pressed: false },
      { key: 'B', label: '每次比较后区间减半', disabled: false, pressed: false },
      { key: 'C', label: '保留不包含目标的一半', disabled: false, pressed: false },
    ],
    textarea: null,
    submit: { present: true, enabled: false, label: '提交答案' },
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

test('a complete visible read-only preview is thinkable, never answerable', () => {
  const result = describePracticePreview(preview())
  assert.equal(result.thinkable, true)
  assert.equal(result.answerable, false)
  assert.equal(result.inputtable, false)
  assert.equal(result.formallyAnswerable, false)
  assert.equal(result.reason, 'preview-readable')

  const judged = evaluatePracticeScene(scene({ preview: preview(), generating: true }))
  assert.equal(judged.thinkable, true)
  assert.equal(judged.thinkableSource, 'preview')
  assert.equal(judged.inputtable, false)
  assert.equal(judged.formallyAnswerable, false)
  assert.equal(judged.reason, 'practice-preview-readonly')
})

test('a preview that grows controls or a formal identity is not a safe preview', () => {
  for (const [overrides, reason] of [
    [{ controlCount: 2 }, 'preview-has-controls'],
    [{ identityPresent: true }, 'preview-has-identity'],
  ]) {
    const result = describePracticePreview(preview(overrides))
    assert.equal(result.thinkable, false)
    assert.equal(result.answerable, false)
    assert.equal(result.reason, reason)
  }
})

test('a hidden or incomplete preview is not thinkable', () => {
  assert.equal(
    describePracticePreview(preview({ style: { display: 'none', visibility: 'visible', opacity: '1' } })).thinkable,
    false,
  )
  assert.equal(
    describePracticePreview(preview({ topmost: false })).reason,
    'preview-occluded',
  )
  const incomplete = describePracticePreview(preview({ options: ['只有一个选项'] }))
  assert.equal(incomplete.thinkable, false)
  assert.equal(incomplete.reason, 'preview-incomplete')
})

test('preview prose leaks are reported against the known answers and explanations', () => {
  const result = describePracticePreview(
    preview({ text: '比较中点后应保留哪一半区间？ 每次比较后区间减半。' }),
    { forbiddenTexts: ['每次比较后区间减半。'] },
  )
  assert.deepEqual(result.leaks, ['每次比较后区间减半。'])
})

test('a formal multiple-choice question is inputtable before it is formally answerable', () => {
  const inputtable = evaluatePracticeScene(scene({ formal: formalChoice() }))
  assert.equal(inputtable.thinkable, true)
  assert.equal(inputtable.thinkableSource, 'formal')
  assert.equal(inputtable.inputtable, true)
  assert.equal(inputtable.formallyAnswerable, false)
  assert.equal(inputtable.reason, 'practice-awaiting-answer-input')

  const picked = formalChoice()
  picked.options[0].pressed = true
  picked.options[1].pressed = true
  picked.submit = { present: true, enabled: true, label: '提交答案' }
  const answerable = evaluatePracticeScene(scene({ formal: picked }))
  assert.equal(answerable.inputtable, true)
  assert.equal(answerable.formallyAnswerable, true)
  assert.deepEqual(answerable.selectedKeys, ['A', 'B'])
  assert.equal(answerable.reason, null)
})

test('a short answer is inputtable when the textarea is editable and formally answerable only with text', () => {
  const empty = formalChoice({
    kindHint: 'short_answer',
    options: [],
    textarea: { present: true, readOnly: false, disabled: false, valueLength: 0, itemId: 'item-short' },
    submit: { present: true, enabled: false, label: '提交答案' },
  })
  const typedScene = scene({ formal: empty })
  const before = evaluatePracticeScene(typedScene)
  assert.equal(before.inputtable, true)
  assert.equal(before.formallyAnswerable, false)
  assert.equal(before.answerMode, 'short_answer')

  const typed = formalChoice({
    kindHint: 'short_answer',
    options: [],
    textarea: { present: true, readOnly: false, disabled: false, valueLength: 6, itemId: 'item-short' },
    submit: { present: true, enabled: true, label: '提交答案' },
  })
  const after = evaluatePracticeScene(scene({ formal: typed }))
  assert.equal(after.inputtable, true)
  assert.equal(after.formallyAnswerable, true)
  assert.equal(after.textItemId, 'item-short')
})

test('a single-choice option click is itself the formal answer', () => {
  const single = formalChoice({ kindHint: 'single_choice' })
  const judged = evaluatePracticeScene(scene({ formal: single }))
  assert.equal(judged.inputtable, true)
  assert.equal(judged.formallyAnswerable, true)
})

test('a regenerating old pack is visible but read-only, not answerable', () => {
  const readOnly = formalChoice({
    options: formalChoice().options.map((item) => ({ ...item, disabled: true })),
    submit: { present: true, enabled: false, label: '提交答案' },
  })
  const judged = evaluatePracticeScene(
    scene({ generating: true, regenerating: true, formal: readOnly }),
  )
  assert.equal(judged.inputtable, false)
  assert.equal(judged.formallyAnswerable, false)
  assert.equal(judged.formalPresent, true)
  assert.equal(judged.reason, 'practice-regenerating-readonly')
})

test('a model block is its own terminal cause and never answerable', () => {
  const blocked = formalChoice({
    packBodyPresent: false,
    activeItemPresent: false,
    options: [],
    submit: { present: false, enabled: false, label: '' },
    failure: {
      present: true,
      kind: 'model',
      text: '还没有可用的模型',
      modelReason: 'no_profile',
      retryAvailable: false,
    },
  })
  const judged = evaluatePracticeScene(scene({ formal: blocked }))
  assert.equal(judged.modelBlocked, true)
  assert.equal(judged.modelReason, 'no_profile')
  assert.equal(judged.formallyAnswerable, false)
  assert.equal(judged.reason, 'model-blocked:no_profile')
})

test('a formal question receipt records the verdict, and answer text is only forbidden before it', () => {
  const secret = '每次比较后区间减半。'
  const before = evaluatePracticeScene(
    scene({ formal: formalChoice(), text: `题干 ${secret}` }),
    { forbiddenTexts: [secret] },
  )
  assert.deepEqual(before.answerLeaks, [secret])

  const answered = formalChoice({
    verdict: {
      present: true,
      tone: 'correct',
      text: `回答正确 ${secret}`,
      pendingJudgement: false,
      notJudged: false,
      reviewReceipt: false,
    },
    submit: { present: false, enabled: false, label: '' },
  })
  const judged = evaluatePracticeScene(
    scene({ formal: answered, text: `回答正确 ${secret}` }),
    { forbiddenTexts: [secret] },
  )
  assert.equal(judged.receiptPresent, true)
  assert.equal(judged.receiptTone, 'correct')
  // The scene judge still reports the presence; replay decides that answer text
  // is allowed only at/after the receipt frame.
  assert.deepEqual(judged.answerLeaks, [secret])
})

test('hint exposure and selected draft keys are recorded distinctly', () => {
  const draft = formalChoice()
  draft.options[0].pressed = true
  draft.hint = { shown: true, expanded: true }
  const judged = evaluatePracticeScene(scene({ formal: draft }))
  assert.equal(judged.hintShown, true)
  assert.deepEqual(judged.selectedKeys, ['A'])
})
