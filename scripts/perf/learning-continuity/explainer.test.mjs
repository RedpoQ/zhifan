// Deterministic cases for the explainer journey (#1243). These pin what the
// learner-visible marks mean, what an old version or a late preview must never
// become, and how the blocking account separates the explainer task from the
// whole workbench while reading or note editing stays usable.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildExplainerReport,
  describeExplainerPreview,
  describeInteraction,
  describeOldBody,
  describePublishedBody,
  summariseExplainerReports,
} from './explainer.mjs'

const viewport = { width: 1440, height: 900 }
const inView = { top: 200, bottom: 320, left: 40, right: 900, width: 860, height: 120 }
const visibleStyle = { display: 'block', visibility: 'visible', opacity: '1' }

const NEW_PREVIEW = ['取中点比较，按结果缩小范围。']
const NEW_FULL = [
  '取中点比较，按结果缩小范围。',
  '每次比较后只保留一半区间继续查找。',
]
const OLD_FULL = ['旧版本的讲解仍然保留在屏幕上。']
const SOURCE_PARA = ['循环条件决定区间是否收敛。']

function placement(overrides = {}) {
  return {
    rect: inView,
    viewport,
    style: visibleStyle,
    topmost: true,
    ...overrides,
  }
}

function bodyFact(text, overrides = {}) {
  return {
    present: true,
    text,
    title: '讲解',
    ...placement(),
    ...overrides,
  }
}

function previewFact(text, overrides = {}) {
  return {
    present: true,
    text,
    title: '讲解',
    ...placement(),
    ...overrides,
  }
}

function interactiveFact(overrides = {}) {
  return {
    present: true,
    ...placement(),
    documentPresent: true,
    srcdocLength: 1000,
    heightMessageAtMs: 100,
    stateMessageAtMs: 110,
    heightMessageCount: 1,
    stateMessageCount: 1,
    stepReadout: '步骤 1 / 2 · 取中点',
    ...overrides,
  }
}

function readingPanel(text = SOURCE_PARA[0], overrides = {}) {
  return {
    panelPresent: true,
    statusAttr: 'loaded',
    blockCount: 1,
    candidates: [
      {
        text,
        ...placement(),
        insideSkeleton: false,
      },
    ],
    ...overrides,
  }
}

function facts({
  body = null,
  preview = null,
  interactive = null,
  generating = false,
  controls = {},
  failure = null,
  blocked = null,
  reading = { panelPresent: false, statusAttr: null, blockCount: 0, candidates: [] },
  scope = { page: 'workbench', view: 'model' },
  noteEditing,
} = {}) {
  const chrome = {
    tabStrip: scope.page === 'workbench',
    title: scope.page === 'workbench',
    workbenchBody: scope.page === 'workbench',
    threadRoute: scope.page === 'workbench',
    analysisRoute: false,
    studyButtonBusy: false,
  }
  return {
    scope,
    reading,
    explainer: blocked
      ? { state: 'blocked', reason: blocked.reason, busy: false }
      : body
        ? { state: 'available', reason: null, busy: false }
        : { state: 'unobserved', reason: null, busy: false },
    practice: { state: 'not_applicable', reason: null, busy: false },
    studyAction: { state: 'not_applicable', reason: null, busy: false },
    noteEditing: noteEditing ?? { state: 'not_applicable', reason: null },
    generation: {
      generating,
      regenerating: generating,
      cancelPresent: generating,
      generatingButton: generating,
      busyButton: generating,
      modelLoading: false,
      controls: {
        generate: { present: Boolean(controls.generate), disabled: Boolean(controls.generateBusy) },
        regenerate: { present: Boolean(controls.regenerate), disabled: false },
        forceInteractive: { present: false, disabled: false },
        retry: { present: false, disabled: false },
      },
      failure: failure ?? { present: false, kind: null, reason: null, text: null },
      blocked: blocked ?? { present: false, reason: null },
      empty: !body && !preview && !blocked,
      preview: preview ?? { present: false },
      body: body ?? { present: false },
      interactive: interactive ?? { present: false, visible: false, documentPresent: false },
    },
    chrome,
  }
}

const GENERATE_PRESS = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 1000,
  onStartControl: false,
  onSourceToggle: false,
  onSourceClose: false,
  onGenerateControl: true,
  generateAction: 'generate',
  onCancelGenerate: false,
  onReopenExplainer: false,
  viewTab: null,
}
const REOPEN_PRESS = {
  ...GENERATE_PRESS,
  atMs: 3000,
  onGenerateControl: false,
  generateAction: null,
  onReopenExplainer: true,
  viewTab: 'model',
}
const CANCEL_PRESS = {
  ...GENERATE_PRESS,
  atMs: 2000,
  onGenerateControl: false,
  generateAction: null,
  onCancelGenerate: true,
}

function verification({
  scenario = 'first-generation',
  artifactRevision = 1,
  sessionState = 'completed',
  regenerate = false,
  modelCalls = 1,
  retries = 0,
  summaryText = scenario === 'failure' || scenario === 'cancel' ? OLD_FULL.join('\n') : NEW_FULL.join('\n'),
  unitBound = true,
  sourceRef = { documentId: 'doc-1', learningUnitId: 'unit-1' },
  sessionArtifactRevision = artifactRevision,
  readbackRevision = artifactRevision,
} = {}) {
  const completed = sessionState === 'completed'
  return {
    session: {
      sessionId: 'exs_1',
      state: sessionState,
      artifactId: completed ? 'art_1' : null,
      artifactRevision: completed ? sessionArtifactRevision : null,
      regenerate,
      forceInteractive: false,
    },
    artifact: {
      artifactId: 'art_1',
      revision: artifactRevision,
      complexity: scenario === 'static' ? 'static_card' : 'interactive',
    },
    readback: {
      httpStatus: 200,
      envelopeStatus: 'cache_hit',
      artifactId: 'art_1',
      revision: readbackRevision,
      summaryMarkdown: summaryText,
      bodyText: summaryText,
    },
    source: {
      unitBound,
      threadSourceRef: sourceRef,
    },
    model: {
      calls: modelCalls,
      retries,
      actions: Array.from({ length: modelCalls }, () => 'explainer'),
      tokenAvailability: {
        available: false,
        reason: 'isolated fake model renders no provider usage; no real provider call',
      },
    },
  }
}

const EXPECTED = {
  preview: NEW_PREVIEW,
  full: NEW_FULL,
  old: OLD_FULL,
  reading: SOURCE_PARA,
}
const EXPECTED_SOURCE = { documentId: 'doc-1', learningUnitId: 'unit-1' }

test('the preview is a visible new sentence, never the old version or hidden text', () => {
  const valid = describeExplainerPreview(previewFact(NEW_PREVIEW[0]), NEW_PREVIEW)
  assert.equal(valid.valid, true)
  const old = describeExplainerPreview(previewFact(OLD_FULL[0]), NEW_PREVIEW)
  assert.equal(old.valid, false)
  assert.equal(old.reason, 'expected-preview-absent')
  const hidden = describeExplainerPreview(
    previewFact(NEW_PREVIEW[0], { style: { ...visibleStyle, opacity: '0' } }),
    NEW_PREVIEW,
  )
  assert.equal(hidden.valid, false)
  assert.equal(hidden.reason, 'hidden-style')
  assert.equal(describeExplainerPreview(null, NEW_PREVIEW).reason, 'preview-absent')
})

test('blank preview or partial sentence is not a first paragraph', () => {
  for (const text of ['', '   ', '取中点比较，还没写完', '正在生成…']) {
    const result = describeExplainerPreview(previewFact(text), NEW_PREVIEW)
    assert.equal(result.valid, false, text)
    assert.equal(result.reason, 'expected-preview-absent')
  }
})

test('the complete body needs every expected new paragraph, not old or partial text', () => {
  const valid = describePublishedBody(bodyFact(NEW_FULL.join('\n')), NEW_FULL)
  assert.equal(valid.valid, true)
  const partial = describePublishedBody(bodyFact(NEW_FULL[0]), NEW_FULL)
  assert.equal(partial.valid, false)
  assert.equal(partial.reason, 'expected-body-absent')
  assert.equal(partial.missing.length, 1)
  const old = describePublishedBody(bodyFact(OLD_FULL[0]), NEW_FULL)
  assert.equal(old.valid, false)
  const oldShown = describeOldBody(bodyFact(OLD_FULL[0]), OLD_FULL)
  assert.equal(oldShown.valid, true)
  assert.equal(describeOldBody(bodyFact(NEW_FULL.join('\n')), OLD_FULL).valid, false)
})

test('interactive content requires a visible frame whose own script reported height and state; static is not applicable', () => {
  assert.equal(describeInteraction(null, false).applicable, false)
  assert.equal(describeInteraction(null, false).reason, 'not-applicable')
  assert.equal(describeInteraction(interactiveFact(), true).ready, true)
  assert.equal(
    describeInteraction(interactiveFact({ heightMessageAtMs: null }), true).reason,
    'frame-height-unreported',
  )
  assert.equal(
    describeInteraction(
      interactiveFact({ stateMessageAtMs: null, stepReadout: null }),
      true,
    ).reason,
    'frame-state-unreported',
  )
  assert.equal(
    describeInteraction(interactiveFact({ documentPresent: false }), true).reason,
    'frame-empty',
  )
  assert.equal(
    describeInteraction(interactiveFact({ topmost: false }), true).reason,
    'occluded',
  )
})

test('a successful first generation records feedback, first paragraph, full body, interaction and official reopen', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 0, facts: facts({ controls: { generate: true } }) },
      { tMs: 900 },
      { tMs: 1016, facts: facts({ generating: true, controls: { generateBusy: true } }) },
      { tMs: 1500, facts: facts({ generating: true, preview: previewFact(NEW_PREVIEW[0]) }) },
      { tMs: 2500, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
      // The learner leaves and returns to the explainer tab: official readback.
      { tMs: 3050, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS, REOPEN_PRESS],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'first-generation',
    expected: EXPECTED,
    deadlineMs: 3050,
    verification: verification(),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.activationToSatisfiedMs, 1500)
  assert.deepEqual(report.marks.generate, {
    activation: {
      atMs: 1000,
      clock: 'page-performance-now',
      type: 'pointerdown',
      key: null,
      generateAction: 'generate',
    },
    feedbackMs: 16,
    firstParagraphMs: 500,
    completeBodyMs: 1500,
    interactionMs: 1500,
    interactionApplicability: 'applicable',
    officialReadbackMs: 2050,
  })
  assert.equal(report.marks.reopen.activation.atMs, 3000)
  assert.equal(report.marks.reopen.bodyReadableMs, 50)
  assert.equal(report.checks.outcomeExpected, true)
  assert.equal(report.checks.interactionOperable, true)
  assert.equal(report.checks.oldVersionKept, undefined)
  assert.equal(Object.values(report.checks).every((value) => value === true), true)
  assert.equal(report.account.driverIdleMs, 1000)
  assert.equal(report.account.task.totalMs, 1484)
  assert.equal(report.account.task.coverage.gapBeforeMs, 16)
  assert.equal(report.account.workbench.unknownMs > 0, true)
})

test('during regeneration the old version stays readable and never counts as the new preview or body', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 500, facts: facts({ body: bodyFact(OLD_FULL[0]), interactive: interactiveFact() }) },
      {
        tMs: 1100,
        facts: facts({
          body: bodyFact(OLD_FULL[0]),
          generating: true,
          controls: { regenerate: true, regenerateBusy: true },
          interactive: interactiveFact(),
        }),
      },
      {
        tMs: 1600,
        facts: facts({
          body: bodyFact(OLD_FULL[0]),
          generating: true,
          preview: previewFact(NEW_PREVIEW[0]),
          interactive: interactiveFact(),
        }),
      },
      {
        tMs: 2600,
        facts: facts({
          body: bodyFact(NEW_FULL.join('\n')),
          interactive: interactiveFact(),
        }),
      },
    ],
    activations: [{ ...GENERATE_PRESS, generateAction: 'regenerate' }],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'regenerate',
    expected: EXPECTED,
    deadlineMs: 2600,
    verification: verification({ scenario: 'regenerate', artifactRevision: 2, regenerate: true }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.marks.generate.firstParagraphMs, 600)
  assert.equal(report.marks.generate.completeBodyMs, 1600)
  assert.equal(report.marks.generate.feedbackMs, 100)
  assert.equal(report.marks.generate.officialReadbackMs, 1600, 'no reopen press falls back to completion read')
  assert.equal(report.marks.reopen, null)
  assert.equal(report.account.task.totalMs, 1500)
})

test('a cancelled regeneration ignores a late preview and keeps the old version', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 500, facts: facts({ body: bodyFact(OLD_FULL[0]), interactive: interactiveFact() }) },
      { tMs: 1100, facts: facts({ body: bodyFact(OLD_FULL[0]), generating: true }) },
      // Preview arrives after the trusted cancel press at 2000: late news.
      {
        tMs: 2200,
        facts: facts({ body: bodyFact(OLD_FULL[0]), preview: previewFact(NEW_PREVIEW[0]) }),
      },
      { tMs: 2400, facts: facts({ body: bodyFact(OLD_FULL[0]) }) },
    ],
    activations: [
      { ...GENERATE_PRESS, generateAction: 'regenerate' },
      CANCEL_PRESS,
    ],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'cancel',
    expected: EXPECTED,
    deadlineMs: 2400,
    verification: verification({
      scenario: 'cancel',
      sessionState: 'cancelled',
      artifactRevision: 1,
      regenerate: true,
    }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'CANCELLED')
  assert.equal(report.marks.generate.firstParagraphMs, null)
  assert.equal(report.marks.generate.completeBodyMs, null)
  assert.equal(report.marks.generate.officialReadbackMs, null)
  assert.equal(report.diagnostics.latePreviewCount, 1)
  assert.equal(report.diagnostics.latePreviews[0].phase, 'after-cancel')
  assert.equal(report.checks.latePreviewNotCounted, true)
  assert.equal(report.checks.oldVersionKept, true)
  assert.equal(report.outcome.kind === 'CANCELLED' && report.checks.outcomeExpected, true)
  assert.equal(report.account.untilMs, 2000, 'waiting stops at cancel, old reading is not a wait')
})

test('a failed generation is FAILED, keeps the old version, and never shows a new complete body', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 500, facts: facts({ body: bodyFact(OLD_FULL[0]), interactive: interactiveFact() }) },
      { tMs: 1100, facts: facts({ body: bodyFact(OLD_FULL[0]), generating: true }) },
      {
        tMs: 1400,
        facts: facts({
          body: bodyFact(OLD_FULL[0]),
          failure: { present: true, kind: 'message', reason: null, text: '生成讲解失败，已有内容已保留，可重试。' },
        }),
      },
      { tMs: 1600, facts: facts({ body: bodyFact(OLD_FULL[0]) }) },
    ],
    activations: [{ ...GENERATE_PRESS, generateAction: 'regenerate' }],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'failure',
    expected: EXPECTED,
    deadlineMs: 1600,
    verification: verification({
      scenario: 'failure',
      sessionState: 'failed',
      artifactRevision: 1,
      regenerate: true,
    }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'explainer-failure')
  assert.equal(report.marks.generate.completeBodyMs, null)
  assert.equal(report.checks.oldVersionKept, true)
  assert.equal(report.checks.outcomeExpected, true)
  assert.equal(report.account.task.totalMs, 500)
})

test('parallel reading keeps the explainer task blocked while the workbench stays usable', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ generating: true }) },
      // The learner opens 原文对照 and can read it while the explanation is still generating.
      {
        tMs: 1400,
        facts: facts({ generating: true, reading: readingPanel() }),
      },
      { tMs: 2000, facts: facts({ generating: true }) },
      { tMs: 2600, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'parallel-reading',
    expected: EXPECTED,
    deadlineMs: 2600,
    verification: verification({ scenario: 'parallel-reading' }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.account.task.totalMs, 1600)
  assert.equal(report.account.workbench.totalMs, 1000)
  assert.ok(report.account.workbench.totalMs < report.account.task.totalMs)
  assert.equal(report.parallel.reading.observed, true)
  assert.ok(report.parallel.reading.ms > 0)
})

test('parallel note editing counts as a usable workbench action without satisfying the explainer task', () => {
  const noteScope = { page: 'workbench', view: 'pitfall' }
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ generating: true }) },
      {
        tMs: 1400,
        facts: facts({
          generating: true,
          scope: noteScope,
          noteEditing: { state: 'available', reason: null },
        }),
      },
      { tMs: 1900, facts: facts({ generating: true }) },
      { tMs: 2600, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'parallel-note',
    expected: EXPECTED,
    deadlineMs: 2600,
    verification: verification({ scenario: 'parallel-note' }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.account.task.totalMs, 1600)
  assert.equal(report.account.workbench.totalMs, 1100)
})

test('a static answer records interaction as not_applicable, never blocked', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ controls: { generate: true } }) },
      { tMs: 1016, facts: facts({ generating: true }) },
      { tMs: 1500, facts: facts({ generating: true, preview: previewFact(NEW_PREVIEW[0]) }) },
      {
        tMs: 2400,
        facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: { present: false } }),
      },
    ],
    activations: [GENERATE_PRESS],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'static',
    expected: EXPECTED,
    expectedInteractive: false,
    deadlineMs: 2400,
    verification: verification({ scenario: 'static' }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.marks.generate.interactionApplicability, 'not_applicable')
  assert.equal(report.marks.generate.interactionMs, null)
  assert.equal(report.checks.interactionApplicable, true)
  assert.equal(report.checks.interactionOperable, undefined)
})

test('no model is an explicit blocked reason, not a timeout or a failure', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      {
        tMs: 0,
        facts: facts({
          blocked: { present: true, reason: 'no_profile' },
          reading: { panelPresent: false, statusAttr: null, blockCount: 0, candidates: [] },
        }),
      },
      { tMs: 200 },
    ],
    activations: [],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'no-model',
    expected: EXPECTED,
    deadlineMs: 200,
    verification: {
      ...verification({ scenario: 'no-model', modelCalls: 0, retries: 0 }),
      session: null,
      artifact: null,
      readback: null,
    },
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.outcome.kind, 'UNOBSERVED')
  assert.equal(report.outcome.reason, 'model-blocked:no_profile')
  assert.equal(report.checks.modelReasonStated, true)
  assert.equal(report.checks.modelCallsExpected, true)
  assert.equal(report.capabilities.states.explainer.reason, 'no_profile')
})

test('only the scenario expected model call count and retry count pass the check', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ controls: { generate: true } }) },
      { tMs: 1016, facts: facts({ generating: true }) },
      { tMs: 1700, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS],
  }
  const retryReport = buildExplainerReport({
    snapshot: { ...snapshot, frames: [...snapshot.frames.slice(0, 2), { tMs: 1700, facts: snapshot.frames[2].facts }] },
    scenario: 'retry',
    expected: EXPECTED,
    deadlineMs: 1700,
    verification: verification({ scenario: 'retry', modelCalls: 2, retries: 1 }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(retryReport.checks.modelCallsExpected, true)
  const wrong = buildExplainerReport({
    snapshot,
    scenario: 'retry',
    expected: EXPECTED,
    deadlineMs: 1700,
    verification: verification({ scenario: 'retry', modelCalls: 1, retries: 0 }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(wrong.checks.modelCallsExpected, false)
})

test('verification mismatches fail the checks instead of becoming a PASS', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ controls: { generate: true } }) },
      { tMs: 1016, facts: facts({ generating: true }) },
      { tMs: 1700, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS],
  }
  const report = buildExplainerReport({
    snapshot,
    scenario: 'first-generation',
    expected: EXPECTED,
    deadlineMs: 1700,
    verification: verification({
      sessionState: 'failed',
      artifactRevision: 2,
      sessionArtifactRevision: 1,
      readbackRevision: 1,
      unitBound: false,
      sourceRef: { documentId: 'other', learningUnitId: 'unit-1' },
      modelCalls: 0,
      retries: 0,
      summaryText: OLD_FULL[0],
    }),
    expectedSource: EXPECTED_SOURCE,
  })
  assert.equal(report.checks.sessionVerified, false)
  assert.equal(report.checks.versionVerified, false)
  assert.equal(report.checks.readbackVerified, false)
  assert.equal(report.checks.sourceVerified, false)
  assert.equal(report.checks.modelCallsExpected, false)
})

test('summary makes a latency claim only for clean satisfied performance runs', () => {
  const baseSnapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: facts({ controls: { generate: true } }) },
      { tMs: 1016, facts: facts({ generating: true }) },
      { tMs: 1700, facts: facts({ body: bodyFact(NEW_FULL.join('\n')), interactive: interactiveFact() }) },
    ],
    activations: [GENERATE_PRESS],
  }
  const ok = buildExplainerReport({
    snapshot: baseSnapshot,
    scenario: 'first-generation',
    expected: EXPECTED,
    deadlineMs: 1700,
    verification: verification(),
    expectedSource: EXPECTED_SOURCE,
  })
  const summary = summariseExplainerReports([ok])
  assert.equal(summary.performanceClaim, true)
  assert.equal(summary.gatePassed, true)
  assert.equal(summary.marks.completeBodyMs, 700)

  const cancelledSnapshot = {
    installedAt: 0,
    frames: [
      { tMs: 500, facts: facts({ body: bodyFact(OLD_FULL[0]) }) },
      { tMs: 1100, facts: facts({ body: bodyFact(OLD_FULL[0]), generating: true }) },
      { tMs: 2200, facts: facts({ body: bodyFact(OLD_FULL[0]) }) },
    ],
    activations: [{ ...GENERATE_PRESS, generateAction: 'regenerate' }, CANCEL_PRESS],
  }
  const cancelled = buildExplainerReport({
    snapshot: cancelledSnapshot,
    scenario: 'cancel',
    expected: EXPECTED,
    deadlineMs: 2200,
    verification: verification({
      scenario: 'cancel',
      sessionState: 'cancelled',
      regenerate: true,
    }),
    expectedSource: EXPECTED_SOURCE,
  })
  const controlledSummary = summariseExplainerReports([cancelled])
  assert.equal(controlledSummary.performanceClaim, false)
  assert.equal(controlledSummary.gatePassed, true)
  assert.deepEqual(controlledSummary.byOutcome, { CANCELLED: 1 })
})
