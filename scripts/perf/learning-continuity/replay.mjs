// Replay of one probe snapshot into the reported account (#1241).
//
// The page collects facts; this module judges them. Keeping judgement here has
// two consequences worth stating: the numbers are reproducible from a saved
// snapshot with no browser, and the deterministic tests exercise exactly the
// code that produced the numbers in the report.
import {
  ACTIONS,
  describeLearningAction,
  describeSourceBody,
  normaliseBodyText,
} from './observe.mjs'
import {
  CLOCKS,
  buildBlockingAccount,
  classifyOutcome,
  isTrustedActivation,
  markDurationMs,
} from './timeline.mjs'

export const PRESS_KINDS = {
  startStudy: 'the press on 开始学习 on the 资料 page',
  openSource: 'the press on 原文对照 inside the thread workbench',
}

function isSourceToggle(target) {
  if (!target || typeof target.closest !== 'function') return false
  const button = target.closest('button')
  if (!button) return false
  return /原文对照/.test(String(button.textContent || ''))
}

// Which learned action the learner performed, from the page's own activation
// record. A synthetic event (`isTrusted: false`) is never a press.
//
// LC-02 (#1242) adds the presses its own journeys use: `workbenchView` (a
// workbench view tab), `resumeLink` (the thread link on the 学习记录 list) and
// `noteBody` (typing into the note editor). 开始学习 and 原文对照 keep their
// exact meaning.
export function pickActivation(activations, kind) {
  const trusted = activations.filter((event) => isTrustedActivation(event))
  const match = trusted.find((event) => {
    switch (kind) {
      case 'startStudy':
        return event.onStartControl === true
      case 'openSource':
        return event.onSourceToggle === true
      case 'workbenchView':
        return event.onViewTab === true && event.type === 'click'
      case 'resumeLink':
        return event.onThreadLink === true && event.type === 'click'
      case 'noteBody':
        return event.onNoteBody === true && event.type === 'keydown'
      default:
        return false
    }
  })
  return match
    ? {
        atMs: match.atMs,
        clock: CLOCKS.page.id,
        type: match.type,
        key: match.key ?? null,
        viewTabId: match.viewTabId ?? null,
      }
    : null
}

// Frames are content-deduplicated by the probe: a frame without facts repeats
// the last full observation. Replaying therefore carries facts forward instead
// of dropping the frame.
export function framesToSamples(frames = [], expected = []) {
  const samples = []
  let carried = null
  for (const frame of frames) {
    if (frame.facts) carried = frame.facts
    if (!carried) continue
    // On the workbench the source panel is the reading surface whether it is
    // open or closed: a closed panel is a blocked reading action, not an
    // inapplicable one. On the 资料 page there is no workbench to read.
    const onWorkbench = carried.scope ? carried.scope.page === 'workbench' : carried.reading.panelPresent
    const reading = onWorkbench
      ? describeSourceBody({ ...carried.reading, expected })
      : null
    const action = describeLearningAction({
      reading,
      explainer: carried.explainer,
      practice: carried.practice,
      studyAction: carried.studyAction,
    })
    samples.push({
      tMs: frame.tMs,
      // On the 资料 page there is no source body to read yet: still not a
      // reading a learner can do, and its own cause. null would let a partial
      // frame vanish from the blocking total.
      taskSatisfied: reading === null ? false : reading.readable,
      learningAction: action.state,
      cause:
        reading === null
          ? 'workbench-not-open'
          : reading.readable
            ? null
            : `source-body-${reading.reason}`,
      reading,
      action,
      chrome: carried.chrome,
    })
  }
  return samples
}

// The report for one journey run. `deadlineMs` is the page-clock instant the
// driver stopped waiting, so a timeout is a measured fact rather than a guess.
function firstMs(samples, afterMs, predicate) {
  for (const sample of samples) {
    if (sample.tMs < afterMs) continue
    if (predicate(sample)) return sample.tMs
  }
  return null
}

function since(activationMs, atMs, clock) {
  if (!Number.isFinite(activationMs) || !Number.isFinite(atMs)) return null
  return markDurationMs(
    { atMs: activationMs, clock },
    { atMs, clock },
  ).valueMs
}

// What each press led to, on the page clock: the immediate acknowledgement
// (feedback), the thread title, the workbench container, the readable body and
// the action taking effect. A mark the run never observed is null, never 0.
export function pressMarks(samples, press, kind) {
  if (!press) return null
  const at = press.atMs
  const clock = CLOCKS.page.id
  const feedbackAt = firstMs(samples, at, (sample) =>
    kind === 'startStudy'
      ? sample.chrome?.studyButtonBusy === true || sample.chrome?.threadRoute === true
      : sample.reading?.panelPresent === true,
  )
  const marks = {
    activation: { atMs: at, clock, type: press.type, key: press.key },
    feedbackMs: since(at, feedbackAt, clock),
  }
  if (kind === 'startStudy') {
    const titleAt = firstMs(samples, at, (sample) => sample.chrome?.title === true)
    const containerAt = firstMs(samples, at, (sample) => sample.chrome?.workbenchBody === true)
    const routeAt = firstMs(samples, at, (sample) => sample.chrome?.threadRoute === true)
    marks.titleMs = since(at, titleAt, clock)
    marks.containerMs = since(at, containerAt, clock)
    marks.actionEffectiveMs = since(at, routeAt, clock)
  } else {
    const bodyAt = firstMs(samples, at, (sample) => sample.taskSatisfied === true)
    marks.bodyVisibleMs = since(at, bodyAt, clock)
    marks.actionEffectiveMs = marks.bodyVisibleMs
  }
  return marks
}

// A run's capability boundary comes from every frame it observed, not just the
// last one: the 开始学习 press happens on the 资料 page, so its study action can
// be decided there while the workbench that follows has no such control. A
// capability that was decided at some point is listed in `decided`; one this
// journey never could decide (or only saw as not applicable for its views) is
// in `undecided` instead of being folded into available or blocked.
export function aggregateCapabilities(samples) {
  const states = {}
  const decided = []
  const undecided = []
  for (const spec of ACTIONS) {
    const seen = samples
      .map((sample) => sample.action?.actions?.[spec.name])
      .filter(Boolean)
    const observedStates = [...new Set(seen.map((value) => value.state))]
    const chosen =
      seen.find((value) => value.state === 'available') ??
      seen.find((value) => value.state === 'blocked') ??
      seen.find((value) => value.state === 'unknown') ??
      seen[seen.length - 1] ?? { state: 'unobserved', reason: null }
    const determinate = observedStates.some(
      (state) => state === 'available' || state === 'blocked',
    )
    states[spec.name] = {
      state: chosen.state,
      reason: chosen.reason ?? null,
      capability: spec.capability,
      observedStates,
    }
    if (determinate) decided.push(spec.capability)
    else undecided.push(spec.capability)
  }
  return { decided, undecided, states }
}

export function buildJourneyReport({
  snapshot,
  expected = [],
  pressKind = 'startStudy',
  deadlineMs = null,
  pageErrors = [],
  networkErrors = [],
  httpErrors = [],
}) {
  const samples = framesToSamples(snapshot.frames ?? [], expected)
  const press = pickActivation(snapshot.activations ?? [], pressKind)
  const openSourcePress = pickActivation(snapshot.activations ?? [], 'openSource')
  const activationMs = press ? press.atMs : null
  const startedAt = samples[0]?.tMs ?? snapshot.installedAt ?? null
  const untilMs = Number.isFinite(deadlineMs)
    ? deadlineMs
    : (samples[samples.length - 1]?.tMs ?? startedAt)

  const satisfiedSample = Number.isFinite(activationMs)
    ? samples.find((sample) => sample.tMs >= activationMs && sample.taskSatisfied === true)
    : null
  const targetSatisfiedAtMs = satisfiedSample ? satisfiedSample.tMs : null

  const error =
    pageErrors.length > 0
      ? { kind: 'page-error', message: pageErrors[0] }
      : networkErrors.length > 0
        ? { kind: 'network-error', message: JSON.stringify(networkErrors[0]) }
        : httpErrors.length > 0
          ? { kind: 'http-error', message: JSON.stringify(httpErrors[0]) }
          : snapshot.probeError
            ? { kind: 'probe-error', message: snapshot.probeError }
            : null

  const outcome = classifyOutcome({
    activationMs,
    cancelled: Boolean(snapshot.cancelReason),
    error,
    targetSatisfiedAtMs,
    deadlineAtMs: Number.isFinite(untilMs) ? untilMs : null,
  })

  // Every trusted press that asks for the target starts a wait: 开始学习, then
  // 原文对照, then a reopen. Waits end when the target is met, so the time a
  // learner spends reading a satisfied page — and the driver's own latency
  // between two presses — is not blocking.
  const sourcePresses = (snapshot.activations ?? []).filter(
    (event) => isTrustedActivation(event) && event.onSourceToggle === true,
  )
  const attemptStartsMs = [...new Set([activationMs, ...sourcePresses.map((event) => event.atMs)])]
    .filter((t) => Number.isFinite(t))
    .sort((a, b) => a - b)
  const account =
    Number.isFinite(activationMs) && Number.isFinite(untilMs)
      ? buildBlockingAccount({ samples, activationMs, untilMs, attemptStartsMs })
      : null

  // Spans where the target was met. More than one span means the body became
  // readable, was blocked again (the learner collapsed or re-rendered it), and
  // came back: the account must show that instead of hiding it in one wait.
  const satisfiedSpans = []
  let openSpan = null
  for (const sample of samples) {
    const met = sample.taskSatisfied === true
    if (met && openSpan === null) openSpan = sample.tMs
    if (!met && openSpan !== null) {
      satisfiedSpans.push({ startMs: openSpan, endMs: sample.tMs })
      openSpan = null
    }
  }
  if (openSpan !== null) satisfiedSpans.push({ startMs: openSpan, endMs: null })

  const last = samples[samples.length - 1] ?? null
  const activationToSatisfiedMs = satisfiedSample
    ? markDurationMs(
        { atMs: activationMs, clock: CLOCKS.page.id },
        { atMs: satisfiedSample.tMs, clock: CLOCKS.page.id },
      )
    : { valueMs: null, clock: CLOCKS.page.id, mixedClock: false, reason: outcome.reason }

  const marks = {
    startStudy: pressMarks(samples, press, 'startStudy'),
    openSource: pressMarks(samples, openSourcePress, 'openSource'),
  }

  return {
    pressKind,
    press,
    openSourcePress,
    marks,
    clocks: {
      samples: CLOCKS.page.id,
      activation: CLOCKS.page.id,
      // Wall clock is recorded by the driver only for correlation; no number
      // above is derived from it.
      correlationOnly: CLOCKS.wall.id,
    },
    activationToSatisfiedMs: activationToSatisfiedMs.valueMs,
    activationToSatisfied: activationToSatisfiedMs,
    outcome,
    account,
    final: last
      ? {
          reading: last.reading,
          action: last.action,
          chrome: last.chrome,
        }
      : null,
    // The measurement boundary, stated per run instead of left implicit.
    capabilities: aggregateCapabilities(samples),
    diagnostics: {
      pageErrors,
      networkErrors,
      httpErrors,
      probeError: snapshot.probeError ?? null,
      cancelled: snapshot.cancelReason ?? null,
    },
    satisfiedSpans,
    reblockCount: satisfiedSpans.length > 1 ? satisfiedSpans.length - 1 : 0,
    sampleCount: samples.length,
    expected: expected.map(normaliseBodyText),
  }
}

// Smallest honest summary of a series of identical runs: what happened, how often,
// and what the waits were. No percentile is invented for a sample of three.
export function summariseReports(reports) {
  const byOutcome = {}
  for (const report of reports) {
    byOutcome[report.outcome.kind] = (byOutcome[report.outcome.kind] ?? 0) + 1
  }
  const values = reports
    .map((report) => report.activationToSatisfiedMs)
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b)
  const pick = (fraction) =>
    values.length === 0 ? null : values[Math.min(values.length - 1, Math.ceil(fraction * values.length) - 1)]
  const account = (path) =>
    reports
      .map((report) => (report.account ? report.account[path] : null))
      .filter(Boolean)
  const taskTotals = account('task').map((item) => item.totalMs).sort((a, b) => a - b)
  const workbenchTotals = account('workbench').map((item) => item.totalMs).sort((a, b) => a - b)
  const fieldMedian = (values) => {
    const picked = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b)
    if (picked.length === 0) return null
    return picked[Math.floor(picked.length / 2)]
  }
  const markFields = {
    startStudy: ['feedbackMs', 'titleMs', 'containerMs', 'actionEffectiveMs'],
    openSource: ['feedbackMs', 'bodyVisibleMs', 'actionEffectiveMs'],
  }
  const marks = {}
  for (const [press, fields] of Object.entries(markFields)) {
    marks[press] = {}
    for (const field of fields) {
      marks[press][field] = fieldMedian(
        reports.map((report) => report.marks?.[press]?.[field]).filter((value) => value !== undefined),
      )
    }
  }

  return {
    runs: reports.length,
    byOutcome,
    marks,
    satisfiedRuns: values.length,
    activationToSatisfiedMs: {
      min: values[0] ?? null,
      median: values.length ? values[Math.floor(values.length / 2)] : null,
      max: values[values.length - 1] ?? null,
      nearestRankP95: pick(0.95),
      all: values,
    },
    taskBlockedMs: {
      min: taskTotals[0] ?? null,
      max: taskTotals[taskTotals.length - 1] ?? null,
      all: taskTotals,
    },
    workbenchBlockedMs: {
      min: workbenchTotals[0] ?? null,
      max: workbenchTotals[workbenchTotals.length - 1] ?? null,
      all: workbenchTotals,
    },
    undecidedCapabilities: [
      ...new Set(reports.flatMap((report) => report.capabilities.undecided)),
    ].sort(),
    // Anything but a clean satisfied run leaves the series unusable as a
    // performance number, and says so instead of averaging over it.
    performanceClaim: values.length === reports.length && reports.length > 0,
  }
}
