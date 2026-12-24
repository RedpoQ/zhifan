// Deterministic cases for the observation semantics of the learning continuity
// measurement (#1241). These run in plain node with no DOM and no browser.
//
// The positive evidence for "the source body is readable" is the fixture text
// this run uploaded, found inside the 原文对照 panel in a block that is fully
// visible on both axes and not covered. Length thresholds and empty-state
// wording are deliberately absent: they cannot tell a summary from a body and
// they reject a genuinely short sentence.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  describeLearningAction,
  describeSourceBody,
  evaluateSourceCandidate,
  normaliseBodyText,
} from './observe.mjs'

const viewport = { width: 1440, height: 900 }
const inView = { top: 240, bottom: 360, left: 40, right: 900, width: 860, height: 120 }
const visibleStyle = { display: 'block', visibility: 'visible', opacity: '1' }
const FIXTURE = [
  '取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。',
  '循环条件决定区间是否收敛；左闭右开与左闭右闭的写法不能混用。',
]

function candidate(overrides = {}) {
  return {
    text: FIXTURE[0],
    rect: inView,
    viewport,
    style: visibleStyle,
    insideSkeleton: false,
    topmost: true,
    expected: FIXTURE,
    ...overrides,
  }
}

test('the fixture body text inside the source panel is the positive', () => {
  const single = evaluateSourceCandidate(candidate())
  assert.equal(single.readable, true)
  assert.equal(single.matchedText, FIXTURE[0].trim())

  const body = describeSourceBody({
    panelPresent: true,
    statusAttr: 'loaded',
    blockCount: 2,
    candidates: [candidate()],
    expected: FIXTURE,
  })
  assert.equal(body.readable, true)
  assert.equal(body.reason, 'readable')
})

test('a short but real sentence still passes, because length is not the test', () => {
  const short = '区间减半。'
  const result = evaluateSourceCandidate(
    candidate({ text: short, expected: [short] }),
  )
  assert.equal(result.readable, true)
})

test('summary, heading and empty-state prose cannot pass as the fixture body', () => {
  for (const text of [
    '持久化正文（非规则摘要）',
    '2 个正文段落',
    '该单元修订暂无正文段落',
    '正在读取正文…',
    '本节摘要',
  ]) {
    const result = evaluateSourceCandidate(candidate({ text }))
    assert.equal(result.readable, false, `expected ${JSON.stringify(text)} to fail`)
    assert.equal(result.reason, 'expected-text-absent')
  }
})

test('the panel itself must be open; a closed 原文对照 is not readable body', () => {
  const closed = describeSourceBody({
    panelPresent: false,
    statusAttr: null,
    blockCount: 0,
    candidates: [],
    expected: FIXTURE,
  })
  assert.equal(closed.readable, false)
  assert.equal(closed.reason, 'source-panel-absent')

  // A block rendered outside the panel carries the same test id and the same
  // text, and still does not count.
  const outside = describeSourceBody({
    panelPresent: false,
    statusAttr: 'loaded',
    blockCount: 7,
    candidates: [candidate()],
    expected: FIXTURE,
  })
  assert.equal(outside.readable, false)
})

test('a loading body never passes, even with painted text', () => {
  const loading = describeSourceBody({
    panelPresent: true,
    statusAttr: 'loading',
    blockCount: 0,
    candidates: [candidate({ text: '正在读取正文…' })],
    expected: FIXTURE,
  })
  assert.equal(loading.readable, false)
  assert.equal(loading.reason, 'body-status-loading')

  const skeleton = evaluateSourceCandidate(candidate({ insideSkeleton: true }))
  assert.equal(skeleton.readable, false)
  assert.equal(skeleton.reason, 'inside-skeleton')
})

test('a block clipped horizontally is not fully visible', () => {
  const clipped = evaluateSourceCandidate(
    candidate({ rect: { top: 240, bottom: 360, left: -120, right: 700, width: 820, height: 120 } }),
  )
  assert.equal(clipped.readable, false)
  assert.equal(clipped.reason, 'not-fully-in-viewport')

  const overflowRight = evaluateSourceCandidate(
    candidate({ rect: { top: 240, bottom: 360, left: 700, right: 1900, width: 1200, height: 120 } }),
  )
  assert.equal(overflowRight.readable, false)
})

test('vertical scrolling is allowed, an off-screen block is not', () => {
  const belowFold = evaluateSourceCandidate(
    candidate({ rect: { top: 880, bottom: 1000, left: 40, right: 900, width: 860, height: 120 } }),
  )
  assert.equal(belowFold.readable, false)
  assert.equal(belowFold.reason, 'not-fully-in-viewport', '20 px visible is under the 50% rule')

  // A block shorter than the viewport must be wholly inside it: 80 of 120 px is
  // a clipped paragraph, not a readable one. Failing closed keeps a partial
  // paint from counting as the body being there.
  const partlyScrolled = evaluateSourceCandidate(
    candidate({ rect: { top: 820, bottom: 940, left: 40, right: 900, width: 860, height: 120 } }),
  )
  assert.equal(partlyScrolled.readable, false)
  assert.equal(partlyScrolled.reason, 'not-fully-in-viewport')

  const longBlock = evaluateSourceCandidate(
    candidate({ rect: { top: 100, bottom: 800, left: 40, right: 900, width: 860, height: 700 } }),
  )
  assert.equal(longBlock.readable, true, 'a long paragraph that fits is readable')
  const tallBlock = evaluateSourceCandidate(
    candidate({ rect: { top: -300, bottom: 600, left: 40, right: 900, width: 860, height: 900 } }),
  )
  assert.equal(tallBlock.readable, false, 'a block taller than the viewport is clipped')

  const zero = evaluateSourceCandidate(
    candidate({ rect: { top: 0, bottom: 0, left: 0, right: 0, width: 0, height: 0 } }),
  )
  assert.equal(zero.readable, false)
})

test('a covered block is not readable, and an unanswerable hit test is not readable either', () => {
  const covered = evaluateSourceCandidate(candidate({ topmost: false }))
  assert.equal(covered.readable, false)
  assert.equal(covered.reason, 'occluded')

  const unknown = evaluateSourceCandidate(candidate({ topmost: null }))
  assert.equal(unknown.readable, false)
  assert.equal(unknown.reason, 'occlusion-unknown')

  for (const style of [
    { display: 'none', visibility: 'visible', opacity: '1' },
    { display: 'block', visibility: 'hidden', opacity: '1' },
    { display: 'block', visibility: 'visible', opacity: '0' },
  ]) {
    const hidden = evaluateSourceCandidate(candidate({ style }))
    assert.equal(hidden.readable, false)
    assert.equal(hidden.reason, 'hidden-style')
  }
})

test('whitespace differences do not break the fixture match', () => {
  const rewrapped = FIXTURE[1].replace('；', '；\n  ')
  assert.equal(normaliseBodyText(rewrapped), normaliseBodyText(FIXTURE[1]))
  assert.equal(evaluateSourceCandidate(candidate({ text: `  ${rewrapped}  ` })).readable, true)
})

test('usable workbench means one meaningful learning action, not a container', () => {
  // Container, title, empty state and a clickable tab strip: none counts.
  const chromeOnly = describeLearningAction({
    reading: { readable: false, reason: 'source-panel-absent' },
    explainer: { state: 'blocked', reason: 'no_profile' },
    practice: { state: 'blocked', reason: 'no_profile' },
    studyAction: { state: 'blocked', reason: 'no-material' },
  })
  assert.equal(chromeOnly.state, 'blocked')
  assert.equal(chromeOnly.available, false)
  assert.deepEqual(chromeOnly.availableActions, [])

  // 阅读原文 is a meaningful learning action, so the workbench is usable even
  // though no model is configured.
  const readingOnly = describeLearningAction({
    reading: { readable: true, reason: 'readable' },
    explainer: { state: 'blocked', reason: 'no_profile' },
    practice: { state: 'blocked', reason: 'no_profile' },
    studyAction: { state: 'blocked', reason: 'no-material' },
  })
  assert.equal(readingOnly.state, 'available')
  assert.equal(readingOnly.available, true)
  assert.deepEqual(readingOnly.availableActions, ['reading'])
})

test('a model failure never stands in for an unavailable source body', () => {
  const report = describeLearningAction({
    reading: { readable: true, reason: 'readable' },
    explainer: { state: 'blocked', reason: 'no_profile' },
    practice: { state: 'blocked', reason: 'no_profile' },
    studyAction: { state: 'available', reason: 'unit-action-visible' },
  })
  assert.equal(report.actions.reading.state, 'available')
  assert.equal(report.actions.explainer.state, 'blocked')
  assert.equal(report.actions.explainer.reason, 'no_profile')
  assert.equal(report.actions.explainer.capability, 'explainer_generation')
  assert.ok(
    !report.actions.explainer.reason.includes('source'),
    'a model reason must not be reported as a source defect',
  )

  const sourceBroken = describeLearningAction({
    reading: { readable: false, reason: 'expected-text-absent' },
    explainer: { state: 'blocked', reason: 'no_profile' },
    practice: { state: 'blocked', reason: 'no_profile' },
    studyAction: { state: 'blocked', reason: 'no-material' },
  })
  assert.equal(sourceBroken.actions.reading.state, 'blocked')
  assert.equal(sourceBroken.actions.reading.reason, 'expected-text-absent')
  assert.equal(sourceBroken.actions.explainer.reason, 'no_profile')
  assert.equal(sourceBroken.state, 'blocked')
  assert.deepEqual(sourceBroken.decidedCapabilities.sort(), [
    'explainer_generation',
    'practice_generation',
    'source_reading',
    'study_action',
  ])
})

test('an undecidable capability read is unknown, not blocked and not available', () => {
  const unknown = describeLearningAction({
    reading: { readable: false, reason: 'source-panel-absent' },
    explainer: { state: 'unknown', reason: 'capability-read-failed' },
    practice: { state: 'blocked', reason: 'no_profile' },
    studyAction: { state: 'unknown', reason: 'no-action-observed' },
  })
  assert.equal(unknown.state, 'unknown')
  assert.equal(unknown.available, false)
  assert.deepEqual(unknown.unknownActions, ['explainer', 'studyAction'])
  assert.deepEqual(unknown.blockedActions, ['reading', 'practice'])
  assert.deepEqual(unknown.undecidedCapabilities.sort(), [
    'explainer_generation',
    'study_action',
  ])

  // A capability the run never even looked at is unobserved, and unobserved is
  // not a product result either.
  const unobserved = describeLearningAction({
    reading: { readable: false, reason: 'source-panel-absent' },
    explainer: { state: 'unobserved' },
    practice: { state: 'unobserved' },
    studyAction: { state: 'unobserved' },
  })
  assert.equal(unobserved.state, 'unknown')
  assert.deepEqual(unobserved.unobservedActions, ['explainer', 'practice', 'studyAction'])
})

test('a free-topic journey has no source body to read, which is not a defect', () => {
  // LC-01 measures a material → 开始学习 journey, so `reading` is not part of it
  // only when the run had no source at all. That is reported as
  // not_applicable and excluded from the workbench state.
  const freeTopic = describeLearningAction({
    reading: null,
    explainer: { state: 'available', reason: 'explainer-cache' },
    practice: { state: 'blocked', reason: 'no_material' },
    studyAction: { state: 'unobserved' },
  })
  assert.equal(freeTopic.actions.reading.state, 'not_applicable')
  assert.deepEqual(freeTopic.notApplicableActions, ['reading'])
  assert.equal(freeTopic.state, 'available')
  assert.deepEqual(freeTopic.availableActions, ['explainer'])

  const noSourceNoModel = describeLearningAction({
    reading: null,
    explainer: { state: 'blocked', reason: 'no_profile' },
    practice: { state: 'blocked', reason: 'no_material' },
    studyAction: { state: 'unobserved' },
  })
  assert.equal(noSourceNoModel.state, 'unknown', 'the unobserved action still decides')
  assert.ok(noSourceNoModel.undecidedCapabilities.includes('source_reading'))
})
