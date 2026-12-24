// Timeline arithmetic for the learning continuity measurement (#1241).
//
// Everything here works on raw per-frame samples collected in the page, so the
// account is reproducible from the sample file alone. Two rules matter most:
//
//   1. Blocking is an interval union. Overlapping causes never add up, and a
//      capability turning available never closes a different task's wait.
//   2. Every number carries the clock it came from. Two different clock domains
//      are never subtracted from each other; that case returns null with
//      `mixedClock: true` instead of a plausible-looking number.

export const CLOCKS = {
  page: {
    id: 'page-performance-now',
    unit: 'ms',
    monotonic: true,
    origin: 'the measured page, from its own document load',
  },
  cdp: {
    id: 'cdp-monotonic-seconds',
    unit: 's',
    monotonic: true,
    origin: 'Chromium DevTools protocol network timestamps',
  },
  wall: {
    id: 'wall-clock',
    unit: 'ms',
    monotonic: false,
    origin: 'the driver process wall clock, recorded for correlation only',
  },
}

export function markDurationMs(from, to) {
  if (!from || !to || typeof from.atMs !== 'number' || typeof to.atMs !== 'number') {
    return {
      valueMs: null,
      clock: to?.clock ?? from?.clock ?? null,
      mixedClock: false,
      reason: 'missing-mark',
    }
  }
  if (from.clock !== to.clock) {
    return { valueMs: null, clock: null, mixedClock: true, reason: 'mixed-clock' }
  }
  return { valueMs: to.atMs - from.atMs, clock: to.clock, mixedClock: false }
}

export function isTrustedActivation(event) {
  return Boolean(event && event.isTrusted === true)
}

// Merge overlapping and touching intervals into a disjoint union. Touching
// spans (end === next start) join, because the same wait continues across one
// observation quantum.
export function mergeIntervals(intervals) {
  const sorted = [...intervals]
    .filter((span) => Number.isFinite(span.startMs) && Number.isFinite(span.endMs))
    .sort((a, b) => a.startMs - b.startMs || a.endMs - b.endMs)
  const merged = []
  for (const span of sorted) {
    const last = merged[merged.length - 1]
    if (!last || span.startMs > last.endMs) {
      merged.push({
        startMs: span.startMs,
        endMs: span.endMs,
        causes: span.cause ? [span.cause] : [],
      })
      continue
    }
    last.endMs = Math.max(last.endMs, span.endMs)
    if (span.cause && !last.causes.includes(span.cause)) last.causes.push(span.cause)
  }
  return merged
}

export function unionTotalMs(intervals) {
  return mergeIntervals(intervals).reduce((sum, span) => sum + (span.endMs - span.startMs), 0)
}

// One segment per observed frame, ending at the next frame, clipped to the
// window. A segment is at most one observation quantum longer than the true
// wait, and the quantum is reported beside the total.
function segments(samples, { fromMs, untilMs, isBlocked, causeOf }) {
  const rows = samples
    .filter((sample) => Number.isFinite(sample.tMs))
    .map((sample) => ({ tMs: sample.tMs, sample }))
    .sort((a, b) => a.tMs - b.tMs)
  const out = []
  for (let index = 0; index < rows.length; index += 1) {
    const { tMs, sample } = rows[index]
    if (tMs < fromMs || tMs > untilMs) continue
    if (!isBlocked(sample)) continue
    const nextT = rows[index + 1]?.tMs
    const endMs = Math.min(Number.isFinite(nextT) ? nextT : untilMs, untilMs)
    if (endMs <= tMs) continue
    out.push({ startMs: tMs, endMs, cause: causeOf(sample) })
  }
  return out
}

// Raw spans where `samples[i][key] === blockedWhen`, merged so overlaps never
// double-count.
export function blockedSpans(samples, { key, fromMs, untilMs, blockedWhen = false }) {
  return mergeIntervals(
    segments(samples, {
      fromMs,
      untilMs,
      isBlocked: (sample) => sample[key] === blockedWhen,
      causeOf: (sample) => sample.cause ?? 'unknown-cause',
    }),
  ).map((span) => ({ startMs: span.startMs, endMs: span.endMs, cause: span.causes[0] ?? null }))
}

export function observationQuantumMs(samples) {
  if (!Array.isArray(samples) || samples.length < 2) return null
  let max = 0
  for (let index = 1; index < samples.length; index += 1) {
    const delta = samples[index].tMs - samples[index - 1].tMs
    if (Number.isFinite(delta) && delta > max) max = delta
  }
  return max > 0 ? max : null
}

function causeTotals(spans, samples) {
  const totals = {}
  const add = (cause, ms) => {
    if (!(ms > 0)) return
    totals[cause] = (totals[cause] ?? 0) + ms
  }
  for (const span of spans) {
    const points = samples.filter((s) => s.tMs >= span.startMs && s.tMs <= span.endMs)
    if (points.length === 0) {
      add(span.cause, span.endMs - span.startMs)
      continue
    }
    let cause = points[0].cause ?? span.cause ?? 'task-blocked'
    let cursor = span.startMs
    for (const sample of points) {
      if (sample.tMs > cursor) add(cause, sample.tMs - cursor)
      cursor = Math.max(cursor, sample.tMs)
      if (sample.cause) cause = sample.cause
    }
    if (span.endMs > cursor) add(cause, span.endMs - cursor)
  }
  return totals
}

function intervalAccount(spanSegments, samples, fromMs, untilMs) {
  const intervals = mergeIntervals(spanSegments).map((span) => ({
    startMs: span.startMs,
    endMs: span.endMs,
    causes: span.causes,
  }))
  // Per-cause time comes from the same segments the union is built from, so a
  // cause that changes inside one continuous wait is still attributed.
  const byCause = {}
  for (const span of spanSegments) {
    byCause[span.cause] = (byCause[span.cause] ?? 0) + (span.endMs - span.startMs)
  }
  const windowSamples = samples.filter((s) => s.tMs >= fromMs && s.tMs <= untilMs)
  const first = windowSamples[0] ?? null
  return {
    intervals,
    totalMs: unionTotalMs(intervals),
    byCause,
    // An interval account is only as good as the frames behind it: say where the
    // first sample sits and whether the window ended with the wait open.
    coverage: {
      startMs: first ? first.tMs : null,
      endMs: windowSamples[windowSamples.length - 1]?.tMs ?? null,
      gapBeforeMs: first ? Math.max(0, first.tMs - fromMs) : fromMs,
      sampleCount: windowSamples.length,
      quantumMs: observationQuantumMs(windowSamples),
    },
    open: intervals.length > 0 && intervals[intervals.length - 1].endMs >= untilMs,
  }
}

// The two separate waits this measurement reports:
//
//   task       this journey's own target is not met yet (LC-01: body readable)
//   workbench  no meaningful learning action is executable, so the learner
//              cannot start any learning work at all
//
// `learningAction` is a describeLearningAction().state per frame: 'available',
// 'blocked' or 'unknown'. Unknown time counts as not usable and is reported on
// its own, so a measurement gap is never presented as a product failure.
export function buildBlockingAccount({
  samples = [],
  activationMs,
  untilMs,
  workbenchKey = 'learningAction',
  attemptStartsMs = null,
}) {
  const from = Number.isFinite(activationMs) ? activationMs : 0
  const until = Number.isFinite(untilMs) ? Math.max(untilMs, from) : from

  // `attemptStartsMs` names the trusted presses that begin a wait for the target
  // (开始学习, then 原文对照, then a reopen). With it, a wait starts at a press and
  // ends when the target is met, so time a learner spends reading a satisfied
  // page — and the driver's own latency between two presses — is not blocking.
  // Without it the account is the plain sample-driven one used when no trusted
  // press exists to anchor a wait.
  let taskSegments
  if (Array.isArray(attemptStartsMs) && attemptStartsMs.length > 0) {
    const attempts = [...new Set(attemptStartsMs)]
      .filter((t) => Number.isFinite(t) && t >= from && t <= until)
      .sort((a, b) => a - b)
    taskSegments = []
    for (const startMs of attempts) {
      const first = samples.find((sample) => sample.tMs >= startMs && sample.tMs <= until)
      if (!first || first.taskSatisfied === true) continue
      const metAfter = samples.find((sample) => sample.tMs > startMs && sample.tMs <= until && sample.taskSatisfied === true)
      const endMs = metAfter ? metAfter.tMs : until
      taskSegments.push({ startMs: first.tMs, endMs, cause: first.cause ?? 'task-blocked' })
    }
  } else {
    taskSegments = segments(samples, {
      fromMs: from,
      untilMs: until,
      // A frame that could not answer the task question (null) is still a wait
      // for that task, not a satisfied one: it belongs in the blocked total.
      isBlocked: (sample) => sample.taskSatisfied !== true,
      causeOf: (sample) => sample.cause ?? 'task-blocked',
    })
  }
  const workbenchSegments = segments(samples, {
    fromMs: from,
    untilMs: until,
    isBlocked: (sample) => sample[workbenchKey] !== 'available',
    causeOf: (sample) =>
      sample[workbenchKey] === 'unknown'
        ? 'capability-unknown'
        : (sample.cause ?? 'workbench-unavailable'),
  })

  const task = intervalAccount(taskSegments, samples, from, until)
  const workbench = intervalAccount(workbenchSegments, samples, from, until)
  const unknownMs = workbenchSegments
    .filter((span) => span.cause === 'capability-unknown')
    .reduce((sum, span) => sum + (span.endMs - span.startMs), 0)

  return {
    fromMs: from,
    untilMs: until,
    task: {
      ...task,
      byCause: causeTotals(mergeIntervals(taskSegments), samples),
    },
    workbench: { ...workbench, unknownMs },
    // Waiting the driver spent before it pressed belongs to the harness, not to
    // the learner.
    driverIdleMs: Math.max(0, from - (samples[0]?.tMs ?? from)),
    coverage: {
      firstSampleMs: samples[0]?.tMs ?? null,
      lastSampleMs: samples[samples.length - 1]?.tMs ?? null,
      sampleCount: samples.length,
      quantumMs: observationQuantumMs(samples),
    },
  }
}

// The four results are separate kinds; a run that never observed the target is
// not a slow run, and a cancelled press is not a failure.
export function classifyOutcome({
  activationMs,
  cancelled = false,
  error = null,
  targetSatisfiedAtMs,
  deadlineAtMs,
}) {
  if (!Number.isFinite(activationMs)) {
    return { kind: 'UNOBSERVED', reason: 'no-trusted-activation', atMs: null }
  }
  if (cancelled) return { kind: 'CANCELLED', reason: 'activation-cancelled', atMs: null }
  if (error) {
    return {
      kind: 'FAILED',
      reason: error.kind ?? 'error',
      atMs: null,
      message: error.message ?? null,
    }
  }
  if (Number.isFinite(targetSatisfiedAtMs)) {
    return { kind: 'SATISFIED', reason: 'body-readable', atMs: targetSatisfiedAtMs }
  }
  if (Number.isFinite(deadlineAtMs)) {
    return { kind: 'TIMEOUT', reason: 'deadline-reached', atMs: deadlineAtMs }
  }
  return { kind: 'UNOBSERVED', reason: 'target-not-observed', atMs: null }
}
