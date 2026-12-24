// Deterministic cases for replaying a saved probe snapshot into the reported
// account (#1241, #1242..). A saved snapshot is the whole evidence for a run,
// so the numbers must be reproducible from it with no browser: these cases are
// that guarantee, and they exercise the same code the real journey uses.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildJourneyReport,
  framesToSamples,
  pickActivation,
  pressMarks,
  summariseReports,
} from './replay.mjs'

const FIXTURE = ['取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。']
const viewport = { width: 1440, height: 900 }
const inView = { top: 300, bottom: 420, left: 40, right: 900, width: 860, height: 120 }
const visibleStyle = { display: 'block', visibility: 'visible', opacity: '1' }

function reading(overrides = {}) {
  return {
    panelPresent: true,
    statusAttr: 'loaded',
    blockCount: 1,
    candidates: [
      {
        text: FIXTURE[0],
        rect: inView,
        viewport,
        style: visibleStyle,
        insideSkeleton: false,
        topmost: true,
      },
    ],
    ...overrides,
  }
}

const analysisChrome = {
  tabStrip: false,
  title: false,
  workbenchBody: false,
  threadRoute: false,
  analysisRoute: true,
  studyButtonBusy: false,
}
const workbenchChrome = {
  tabStrip: true,
  title: true,
  workbenchBody: true,
  threadRoute: true,
  analysisRoute: false,
  studyButtonBusy: false,
}

function analysisFacts(overrides = {}) {
  return {
    scope: { page: 'analysis', view: null },
    reading: { panelPresent: false, statusAttr: null, blockCount: 0, candidates: [] },
    explainer: { state: 'not_applicable', reason: null },
    practice: { state: 'not_applicable', reason: null },
    studyAction: { state: 'available', reason: null, busy: false },
    chrome: analysisChrome,
    ...overrides,
  }
}

function workbenchFacts({ reading: body = reading(), chrome = workbenchChrome, ...rest } = {}) {
  return {
    scope: { page: 'workbench', view: 'model' },
    reading: body,
    explainer: { state: 'blocked', reason: 'no_profile', busy: false },
    practice: { state: 'not_applicable', reason: null, busy: false },
    studyAction: { state: 'not_applicable', reason: null, busy: false },
    chrome,
    ...rest,
  }
}

const START_ACTIVATION = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 900,
  onStartControl: true,
  onSourceToggle: false,
  onSourceClose: false,
}
const SOURCE_ACTIVATION = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 1100,
  onStartControl: false,
  onSourceToggle: true,
  onSourceClose: false,
}

test('a trusted press on 开始学习 is the activation; a synthetic one is not', () => {
  const press = pickActivation(
    [
      { ...START_ACTIVATION, type: 'pointerdown', isTrusted: false, atMs: 10 },
      START_ACTIVATION,
      { ...START_ACTIVATION, type: 'click', atMs: 905 },
    ],
    'startStudy',
  )
  assert.equal(press.atMs, 900)
  assert.equal(press.clock, 'page-performance-now')

  assert.equal(
    pickActivation([{ ...START_ACTIVATION, isTrusted: false }], 'startStudy'),
    null,
  )
})

test('opening 原文对照 and closing it are different presses', () => {
  const opened = pickActivation(
    [
      { ...START_ACTIVATION, atMs: 100 },
      SOURCE_ACTIVATION,
      { ...SOURCE_ACTIVATION, onSourceToggle: false, onSourceClose: true, atMs: 2000 },
    ],
    'openSource',
  )
  assert.equal(opened.atMs, 1100)
  // A close press is never reported as the opening press.
  assert.equal(
    pickActivation(
      [{ ...SOURCE_ACTIVATION, onSourceToggle: false, onSourceClose: true }],
      'openSource',
    ),
    null,
  )
})

test('frames are carried forward, because the probe deduplicates unchanged ones', () => {
  const samples = framesToSamples(
    [
      { tMs: 0, facts: workbenchFacts() },
      { tMs: 16 },
      { tMs: 33 },
      { tMs: 50, facts: workbenchFacts({ reading: reading({ panelPresent: false }) }) },
    ],
    FIXTURE,
  )
  assert.equal(samples.length, 4)
  assert.equal(samples[1].taskSatisfied, true, 'a carried frame keeps the last observation')
  assert.equal(samples[3].taskSatisfied, false, 'a closed panel is blocked, not satisfied')
  assert.equal(samples[3].cause, 'source-body-source-panel-absent')
})

test('the 资料 page has no source body to read yet, and that is not readable', () => {
  const samples = framesToSamples([{ tMs: 0, facts: analysisFacts() }, { tMs: 16 }], FIXTURE)
  assert.equal(samples[0].taskSatisfied, false)
  assert.equal(samples[0].reading, null)
  assert.deepEqual(samples[0].action.availableActions, ['studyAction'])
})

test('a run where the body only appears after the press reports both waits', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 0, facts: analysisFacts() },
      { tMs: 880 },
      // Press lands at 900. The workbench opens, the source panel is still
      // closed, and the body is loading behind it.
      {
        tMs: 920,
        facts: workbenchFacts({
          reading: reading({ panelPresent: false, statusAttr: 'loading', blockCount: 0, candidates: [] }),
          chrome: { ...workbenchChrome, studyButtonBusy: true },
        }),
      },
      {
        tMs: 1050,
        facts: workbenchFacts({
          reading: reading({ panelPresent: false, statusAttr: 'loaded', blockCount: 0, candidates: [] }),
          chrome: { ...workbenchChrome, studyButtonBusy: false },
        }),
      },
      // 原文对照 press at 1100; the panel mounts empty, then loads its block.
      {
        tMs: 1130,
        facts: workbenchFacts({ reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }) }),
      },
      { tMs: 1300, facts: workbenchFacts() },
      { tMs: 1420 },
    ],
    activations: [START_ACTIVATION, SOURCE_ACTIVATION],
  }

  const report = buildJourneyReport({
    snapshot,
    expected: FIXTURE,
    pressKind: 'startStudy',
    deadlineMs: 1420,
  })

  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.activationToSatisfiedMs, 400, 'from the 开始学习 press to the readable body')
  assert.deepEqual(report.marks.startStudy, {
    activation: { atMs: 900, clock: 'page-performance-now', type: 'pointerdown', key: null },
    feedbackMs: 20,
    titleMs: 20,
    containerMs: 20,
    actionEffectiveMs: 20,
  })
  assert.deepEqual(report.marks.openSource, {
    activation: { atMs: 1100, clock: 'page-performance-now', type: 'pointerdown', key: null },
    feedbackMs: 30,
    bodyVisibleMs: 200,
    actionEffectiveMs: 200,
  })

  // The account starts at the 开始学习 press and only counts what frames saw.
  assert.equal(report.account.driverIdleMs, 900)
  assert.equal(report.account.task.coverage.gapBeforeMs, 20)
  // 920→1050 (panel closed, loading body), 1050→1130 (panel closed, no block),
  // 1130→1300 (panel open, loading body).
  assert.equal(report.account.task.totalMs, 380)
  assert.equal(report.account.task.byCause['source-body-source-panel-absent'], 210)
  assert.equal(report.account.task.byCause['source-body-body-status-loading'], 170)
  assert.equal(report.account.workbench.totalMs, 380)
  assert.equal(report.account.workbench.unknownMs, 0)
  assert.equal(report.capabilities.states.reading.state, 'available')
  assert.equal(report.capabilities.states.explainer.reason, 'no_profile')
  // The 资料 page decided the study action before the workbench replaced it:
  // the run boundary keeps that fact and only calls the unlooked-at practice
  // capability undecided.
  assert.equal(report.capabilities.states.studyAction.state, 'available')
  assert.deepEqual(report.capabilities.decided, [
    'source_reading',
    'explainer_generation',
    'study_action',
  ])
  assert.deepEqual(report.capabilities.undecided, ['practice_generation'])
  assert.deepEqual(report.capabilities.states.practice.observedStates, ['not_applicable'])
})

test('a later re-block after the body was readable yields a second span', () => {
  const snapshot = {
    installedAt: 0,
    frames: [
      { tMs: 1000, facts: workbenchFacts({ reading: reading({ panelPresent: false }) }) },
      { tMs: 1200, facts: workbenchFacts() },
      // The learner collapses 原文对照 and opens it again.
      { tMs: 1400, facts: workbenchFacts({ reading: reading({ panelPresent: false }) }) },
      { tMs: 1700, facts: workbenchFacts() },
    ],
    activations: [
      { ...START_ACTIVATION, atMs: 1000 },
      // The reopen press is the start of the second wait; the frames between
      // the close and the press are the driver acting, not the learner waiting.
      { type: 'pointerdown', isTrusted: true, atMs: 1350, onStartControl: false, onSourceToggle: true, onSourceClose: false, key: null },
    ],
  }
  const report = buildJourneyReport({ snapshot, expected: FIXTURE, deadlineMs: 1700 })
  assert.equal(report.activationToSatisfiedMs, 200)
  assert.equal(report.reblockCount, 1)
  assert.equal(report.satisfiedSpans.length, 2)
  assert.deepEqual(
    report.account.task.intervals.map((span) => [span.startMs, span.endMs]),
    [
      [1000, 1200],
      [1400, 1700],
    ],
  )
  assert.equal(report.account.task.totalMs, 500)
})

test('a run with no trusted press is UNOBSERVED, not a fast run', () => {
  const report = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [{ tMs: 0, facts: workbenchFacts() }, { tMs: 16 }],
      activations: [{ ...START_ACTIVATION, isTrusted: false }],
    },
    expected: FIXTURE,
    pressKind: 'startStudy',
    deadlineMs: 5000,
  })
  assert.equal(report.outcome.kind, 'UNOBSERVED')
  assert.equal(report.outcome.reason, 'no-trusted-activation')
  assert.equal(report.activationToSatisfiedMs, null)
  assert.equal(report.account, null, 'no press means no interval to account for')
  assert.equal(report.marks.startStudy, null)
  assert.equal(report.marks.openSource, null)
})

test('a page error is FAILED, and the partial wait is still accounted', () => {
  const report = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [
        {
          tMs: 900,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
        {
          tMs: 1600,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
      ],
      activations: [{ ...START_ACTIVATION, atMs: 900 }],
    },
    expected: FIXTURE,
    deadlineMs: 1600,
    pageErrors: ['Cannot read properties of null'],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'page-error')
  assert.equal(report.account.task.totalMs, 700)
})

test('a timed-out wait says so and keeps its blocking account open', () => {
  const report = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [
        {
          tMs: 500,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
        {
          tMs: 900,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
      ],
      activations: [{ ...START_ACTIVATION, atMs: 500 }],
    },
    expected: FIXTURE,
    deadlineMs: 900,
  })
  assert.equal(report.outcome.kind, 'TIMEOUT')
  assert.equal(report.outcome.atMs, 900)
  assert.equal(report.account.task.open, true)
  assert.equal(report.account.task.totalMs, 400)
})

test('a cancelled press is CANCELLED, not a failure', () => {
  const report = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [{ tMs: 500, facts: workbenchFacts() }],
      activations: [{ ...START_ACTIVATION, atMs: 500 }],
      cancelReason: 'driver-stopped',
    },
    expected: FIXTURE,
    deadlineMs: 700,
  })
  assert.equal(report.outcome.kind, 'CANCELLED')
})

test('a summary refuses a performance claim when any run did not settle', () => {
  const ok = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [
        {
          tMs: 900,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
        { tMs: 1200, facts: workbenchFacts() },
      ],
      activations: [{ ...START_ACTIVATION, atMs: 900 }],
    },
    expected: FIXTURE,
    deadlineMs: 1200,
  })
  const bad = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [{ tMs: 0, facts: workbenchFacts() }],
      activations: [],
    },
    expected: FIXTURE,
    deadlineMs: 100,
  })
  const summary = summariseReports([ok, bad])
  assert.equal(summary.runs, 2)
  assert.equal(summary.satisfiedRuns, 1)
  assert.equal(summary.byOutcome.SATISFIED, 1)
  assert.equal(summary.byOutcome.UNOBSERVED, 1)
  assert.equal(summary.performanceClaim, false)
  assert.deepEqual(summary.activationToSatisfiedMs.all, [300])
})

test('a summary of one run reports no percentile it cannot support', () => {
  const report = buildJourneyReport({
    snapshot: {
      installedAt: 0,
      frames: [
        {
          tMs: 100,
          facts: workbenchFacts({
            reading: reading({ statusAttr: 'loading', blockCount: 0, candidates: [] }),
          }),
        },
        { tMs: 400, facts: workbenchFacts() },
      ],
      activations: [{ ...START_ACTIVATION, atMs: 100 }],
    },
    expected: FIXTURE,
    deadlineMs: 400,
  })
  const summary = summariseReports([report])
  assert.equal(summary.activationToSatisfiedMs.median, 300)
  assert.equal(summary.activationToSatisfiedMs.nearestRankP95, 300)
  assert.equal(summary.taskBlockedMs.min, 300)
  assert.equal(summary.performanceClaim, true)
  assert.deepEqual(summary.marks.startStudy, {
    feedbackMs: 0,
    titleMs: 0,
    containerMs: 0,
    actionEffectiveMs: 0,
  })
})

test('pressMarks reports a mark it never observed as null, not zero', () => {
  const samples = framesToSamples(
    [
      {
        tMs: 100,
        facts: analysisFacts({ chrome: { ...analysisChrome, studyButtonBusy: true } }),
      },
    ],
    FIXTURE,
  )
  const marks = pressMarks(samples, { atMs: 100, type: 'pointerdown', key: null }, 'startStudy')
  assert.equal(marks.feedbackMs, 0)
  assert.equal(marks.titleMs, null)
  assert.equal(marks.containerMs, null)
  assert.equal(marks.actionEffectiveMs, null)
  assert.equal(pressMarks(samples, null, 'startStudy'), null)
})


test('an unexpected HTTP error fails the run instead of leaving a clean outcome', () => {
  const snapshot = {
    installedAt: 0,
    frames: [{ tMs: 0, facts: analysisFacts() }, { tMs: 500, facts: workbenchFacts() }],
    activations: [{ ...START_ACTIVATION, atMs: 100 }],
  }
  const report = buildJourneyReport({
    snapshot,
    expected: FIXTURE,
    pressKind: 'startStudy',
    deadlineMs: 500,
    httpErrors: [{ url: 'http://127.0.0.1:3187/api/learning-units', status: 500 }],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'http-error')
})

test('LC-02 presses stay distinguishable from 开始学习 and 原文对照 (#1242)', () => {
  const viewPress = {
    type: 'click',
    isTrusted: true,
    atMs: 500,
    onStartControl: false,
    onSourceToggle: false,
    onSourceClose: false,
    onViewTab: true,
    viewTabId: 'workbench-view-pitfall',
    onThreadLink: false,
    onNoteBody: false,
    key: null,
  }
  const linkPress = { ...viewPress, atMs: 700, onViewTab: false, viewTabId: null, onThreadLink: true }
  const keyPress = {
    ...viewPress,
    type: 'keydown',
    atMs: 650,
    onViewTab: false,
    viewTabId: null,
    onNoteBody: true,
    key: 'l',
  }
  const synthetic = { ...viewPress, isTrusted: false, atMs: 10 }

  const pickedView = pickActivation([synthetic, viewPress], 'workbenchView')
  assert.equal(pickedView.atMs, 500)
  assert.equal(pickedView.viewTabId, 'workbench-view-pitfall')
  assert.equal(pickActivation([synthetic], 'workbenchView'), null)

  assert.equal(pickActivation([START_ACTIVATION, linkPress], 'resumeLink').atMs, 700)
  // A 开始学习 press is never a thread-list link press and vice versa.
  assert.equal(pickActivation([START_ACTIVATION], 'resumeLink'), null)
  assert.equal(pickActivation([linkPress], 'startStudy'), null)

  // Only a trusted keydown in the note body is the typing activation.
  assert.equal(pickActivation([viewPress, keyPress], 'noteBody').atMs, 650)
  assert.equal(pickActivation([viewPress], 'noteBody'), null)
})
