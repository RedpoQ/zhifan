// Deterministic cases for the timing and blocking account of the learning
// continuity measurement (#1241). The account is built from raw per-frame
// samples, so every case here is a fixed sample series with a known answer.
//
// Two different questions stay apart:
//   taskSatisfied   this journey's own target (LC-01: valid body readable)
//   learningAction  "available" only when at least one meaningful learning
//                   action is executable; a container, the thread title, an
//                   empty state or a clickable tab strip does not qualify, and
//                   an undecidable read is "unknown", never "available".
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  CLOCKS,
  blockedSpans,
  buildBlockingAccount,
  classifyOutcome,
  isTrustedActivation,
  markDurationMs,
  mergeIntervals,
  observationQuantumMs,
  unionTotalMs,
} from './timeline.mjs'

// samples: one row per observed frame.
//   [tMs, taskSatisfied, learningAction, cause]
function frames(rows) {
  return rows.map(([tMs, taskSatisfied, learningAction, cause]) => ({
    tMs,
    taskSatisfied,
    learningAction,
    cause,
  }))
}

test('blocking spans are joined by interval union, never by summing overlaps', () => {
  const merged = mergeIntervals([
    { startMs: 10, endMs: 40, cause: 'awaiting-feedback' },
    { startMs: 30, endMs: 60, cause: 'body-not-readable' },
    { startMs: 60, endMs: 80, cause: 'body-not-readable' },
    { startMs: 100, endMs: 120, cause: 'workbench-unavailable' },
  ])
  assert.equal(merged.length, 2)
  assert.deepEqual([merged[0].startMs, merged[0].endMs], [10, 80])
  assert.deepEqual(merged[0].causes.sort(), ['awaiting-feedback', 'body-not-readable'])
  assert.deepEqual([merged[1].startMs, merged[1].endMs], [100, 120])
  // 70 merged + 20 disjoint; the naive sum would over-count by 10.
  assert.equal(unionTotalMs(merged), 90)
  assert.equal(
    unionTotalMs([
      { startMs: 10, endMs: 40 },
      { startMs: 30, endMs: 60 },
    ]),
    50,
  )
  assert.equal(unionTotalMs([]), 0)
})

test('an available learning action does not end a different task wait', () => {
  const samples = frames([
    [1000, false, 'blocked', 'awaiting-feedback'],
    // The container and the thread title are on screen, but no learning action
    // is executable yet: the workbench is still fully blocked.
    [1100, false, 'blocked', 'workbench-unavailable'],
    // 阅读原文 became available. That does not satisfy this journey's target,
    // which is the explainer body, so the task wait keeps running.
    [1300, false, 'available', 'body-not-readable'],
    [1500, true, 'available', null],
    [1600, true, 'available', null],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 1000, untilMs: 1600 })
  assert.equal(account.task.totalMs, 500)
  assert.deepEqual(
    account.task.intervals.map((span) => [span.startMs, span.endMs]),
    [[1000, 1500]],
  )
  assert.equal(account.workbench.totalMs, 300)
  assert.deepEqual(
    account.workbench.intervals.map((span) => [span.startMs, span.endMs]),
    [[1000, 1300]],
  )
  assert.equal(account.task.byCause['body-not-readable'], 200)
  assert.equal(account.task.byCause['awaiting-feedback'], 100)
})

test('workbench blocking ends only when a learning action becomes available', () => {
  const samples = frames([
    [0, false, 'blocked', 'workbench-unavailable'],
    // Title, container, empty state and tabs are all present: still not usable.
    [300, false, 'blocked', 'workbench-unavailable'],
    [500, false, 'available', 'body-not-readable'],
    [900, true, 'available', null],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 0, untilMs: 1000 })
  assert.equal(account.workbench.totalMs, 500)
  assert.equal(account.workbench.intervals.length, 1)
  assert.equal(account.task.totalMs, 900)
})

test('an undecidable action read is unknown, not available and not a failure', () => {
  const samples = frames([
    [0, false, 'unknown', 'capability-unknown'],
    [200, false, 'blocked', 'capability-blocked'],
    [500, false, 'available', 'body-not-readable'],
    [800, true, 'available', null],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 0, untilMs: 900 })
  assert.equal(account.workbench.unknownMs, 200)
  assert.equal(account.workbench.totalMs, 500)
  assert.equal(account.workbench.byCause['capability-unknown'], 200)
  assert.equal(account.workbench.byCause['capability-blocked'], 300)
  // Unknown time is counted as not-usable, but it is reported on its own so a
  // measurement gap is never presented as a product failure.
  assert.equal(account.workbench.unknownMs + 300, account.workbench.totalMs)
})

test('a task that is blocked again after it succeeded yields two spans', () => {
  const samples = frames([
    [1000, false, 'available', 'body-not-readable'],
    [1300, true, 'available', null],
    // The learner collapses and reopens 原文对照: the body goes back to
    // unavailable and the wait counts again as its own span.
    [1400, false, 'blocked', 'body-not-readable'],
    [1700, true, 'available', null],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 1000, untilMs: 1700 })
  assert.deepEqual(
    account.task.intervals.map((span) => [span.startMs, span.endMs]),
    [
      [1000, 1300],
      [1400, 1700],
    ],
  )
  assert.equal(account.task.totalMs, 600)
  assert.deepEqual(
    account.workbench.intervals.map((span) => [span.startMs, span.endMs]),
    [[1400, 1700]],
  )
})

test('spans clamp to the deadline and report the clamp', () => {
  const samples = frames([
    [1000, false, 'blocked', 'awaiting-feedback'],
    [1400, false, 'blocked', 'awaiting-feedback'],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 1000, untilMs: 1200 })
  assert.deepEqual(
    account.task.intervals.map((span) => [span.startMs, span.endMs]),
    [[1000, 1200]],
  )
  assert.equal(account.task.open, true, 'the task was still blocked when the wait ended')
})

test('spans start at the press, not at the page load that preceded it', () => {
  // The driver waits ~900 ms before it presses; the page has been sampling since
  // its own load. Only the interval after the press belongs to the press.
  const samples = frames([
    [0, false, 'blocked', 'awaiting-feedback'],
    [900, false, 'blocked', 'awaiting-feedback'],
    [940, false, 'blocked', 'body-not-readable'],
    [1200, true, 'available', null],
  ])
  const account = buildBlockingAccount({ samples, activationMs: 900, untilMs: 1300 })
  assert.equal(account.task.intervals[0].startMs, 900)
  assert.equal(account.task.totalMs, 300)
  assert.equal(account.driverIdleMs, 900)
})

test('untrusted synthetic activation is not a press', () => {
  assert.equal(isTrustedActivation({ isTrusted: true }), true)
  assert.equal(isTrustedActivation({ isTrusted: false }), false)
  assert.equal(isTrustedActivation(null), false)
  const outcome = classifyOutcome({
    activationMs: null,
    cancelled: false,
    error: null,
    targetSatisfiedAtMs: 700,
    deadlineAtMs: 5000,
  })
  assert.equal(outcome.kind, 'UNOBSERVED')
  assert.equal(outcome.reason, 'no-trusted-activation')
})

test('unobserved, failed, cancelled and timed out are four separate results', () => {
  const satisfied = classifyOutcome({
    activationMs: 500,
    cancelled: false,
    error: null,
    targetSatisfiedAtMs: 1400,
    deadlineAtMs: 9000,
  })
  assert.equal(satisfied.kind, 'SATISFIED')
  assert.equal(satisfied.reason, 'body-readable')
  assert.equal(satisfied.atMs, 1400)

  const failed = classifyOutcome({
    activationMs: 500,
    cancelled: false,
    error: { kind: 'page-error', message: 'boom' },
    targetSatisfiedAtMs: null,
    deadlineAtMs: 9000,
  })
  assert.equal(failed.kind, 'FAILED')
  assert.equal(failed.reason, 'page-error')

  const cancelled = classifyOutcome({
    activationMs: 500,
    cancelled: true,
    error: null,
    targetSatisfiedAtMs: null,
    deadlineAtMs: 9000,
  })
  assert.equal(cancelled.kind, 'CANCELLED')
  assert.equal(cancelled.reason, 'activation-cancelled')

  const timedOut = classifyOutcome({
    activationMs: 500,
    cancelled: false,
    error: null,
    targetSatisfiedAtMs: null,
    deadlineAtMs: 9000,
  })
  assert.equal(timedOut.kind, 'TIMEOUT')
  assert.equal(timedOut.atMs, 9000)

  const neverObserved = classifyOutcome({
    activationMs: 500,
    cancelled: false,
    error: null,
    targetSatisfiedAtMs: null,
    deadlineAtMs: null,
  })
  assert.equal(neverObserved.kind, 'UNOBSERVED')
  assert.equal(neverObserved.reason, 'target-not-observed')
})

test('spans that never saw a frame are reported as uncovered, not as zero', () => {
  const samples = frames([[1000, true, 'available', null]])
  const spans = blockedSpans(samples, {
    key: 'taskSatisfied',
    fromMs: 0,
    untilMs: 1200,
    blockedWhen: false,
  })
  assert.deepEqual(spans, [])
  const account = buildBlockingAccount({ samples, activationMs: 0, untilMs: 1200 })
  assert.equal(account.task.totalMs, 0)
  assert.equal(account.task.coverage.startMs, 1000)
  assert.equal(account.task.coverage.gapBeforeMs, 1000)
})

test('cross-clock arithmetic is refused instead of silently mixing domains', () => {
  assert.deepEqual(
    markDurationMs(
      { atMs: 900, clock: CLOCKS.page.id },
      { atMs: 940, clock: CLOCKS.page.id },
    ),
    { valueMs: 40, clock: 'page-performance-now', mixedClock: false },
  )
  const mixed = markDurationMs(
    { atMs: 900, clock: CLOCKS.page.id },
    { atMs: 1.4, clock: CLOCKS.cdp.id },
  )
  assert.equal(mixed.valueMs, null)
  assert.equal(mixed.mixedClock, true)
  assert.equal(mixed.reason, 'mixed-clock')
  assert.equal(markDurationMs(null, { atMs: 1, clock: CLOCKS.page.id }).valueMs, null)
  // Each clock states its own unit and whether it is monotonic.
  assert.equal(CLOCKS.page.unit, 'ms')
  assert.equal(CLOCKS.cdp.unit, 's')
  assert.equal(CLOCKS.wall.monotonic, false)
})

test('observation quantum comes from the real frame deltas', () => {
  assert.equal(
    observationQuantumMs([{ tMs: 0 }, { tMs: 16 }, { tMs: 33 }, { tMs: 50 }]),
    17,
  )
  assert.equal(observationQuantumMs([{ tMs: 5 }]), null)
  assert.equal(observationQuantumMs([]), null)
})

test('a wait starts at a trusted press and excludes satisfied time and driver latency', () => {
  const samples = [
    { tMs: 1000, taskSatisfied: false, cause: 'source-body-loading', learningAction: 'blocked' },
    { tMs: 1200, taskSatisfied: true, cause: null, learningAction: 'available' },
    { tMs: 1300, taskSatisfied: true, cause: null, learningAction: 'available' },
    { tMs: 1400, taskSatisfied: false, cause: 'source-body-source-panel-absent', learningAction: 'blocked' },
    { tMs: 1550, taskSatisfied: false, cause: 'source-body-no-body-block', learningAction: 'blocked' },
    { tMs: 1700, taskSatisfied: true, cause: null, learningAction: 'available' },
  ]
  // The reopen press is at 1500: the 100ms before it belongs to the driver,
  // not to the learner's wait, and the satisfied span 1200–1400 is not blocking.
  const account = buildBlockingAccount({
    samples,
    activationMs: 990,
    untilMs: 1700,
    attemptStartsMs: [990, 1500],
  })
  assert.equal(account.task.totalMs, 200 + 150)
  assert.deepEqual(
    account.task.intervals.map((span) => [span.startMs, span.endMs]),
    [
      [1000, 1200],
      [1550, 1700],
    ],
  )
  assert.equal(account.task.byCause['source-body-loading'], 200)
  assert.equal(account.task.byCause['source-body-no-body-block'], 150)
})
