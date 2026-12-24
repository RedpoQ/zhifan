// LC-02 (#1242): starting learning, reopening a thread, resuming previous work,
// and the learner's own proactive reading / note journeys.
//
// The page only presses real controls and reads what it sees; this module
// judges. Everything a run claims — created vs reused vs replayed, thread and
// source version, note edit really persisted, restored state, write accounting,
// the split before/after the user's own choice — is decided by pure functions
// here, so the deterministic tests exercise exactly the code that produced a
// saved report and the report is reproducible from `snapshot.json` +
// `readback.json` with no browser.
//
// The field names `marks`, `account`, `outcome`, `capabilities`, `diagnostics`
// keep the LC-01 meanings (scripts/perf/learning-continuity/README.md); a run
// only adds its own scenario fields beside them.
import { normaliseBodyText } from './observe.mjs'
import {
  aggregateCapabilities,
  framesToSamples,
  pickActivation,
  pressMarks,
  summariseReports,
} from './replay.mjs'
import {
  CLOCKS,
  buildBlockingAccount,
  classifyOutcome,
  isTrustedActivation,
  markDurationMs,
} from './timeline.mjs'

export const SCENARIOS = ['first-create', 'reopen', 'resume', 'source-reading', 'note-edit']

export const TEMPERATURES = ['cold', 'warm']

// What `POST /api/study-threads/open-unit` says it did, and the HTTP status the
// API contract pairs with it: 201 for an actual creation, 200 for a reuse or a
// replayed receipt. A body and a status that disagree are not a receipt this
// run can classify.
export const RECEIPT_KINDS = {
  applied: { kind: 'created', httpStatus: 201 },
  reused: { kind: 'reused', httpStatus: 200 },
  already_applied: { kind: 'replayed', httpStatus: 200 },
}

export function classifyOpenReceipt({ httpStatus = null, body = null } = {}) {
  const status = body && typeof body === 'object' && typeof body.status === 'string' ? body.status : null
  const spec = status ? (RECEIPT_KINDS[status] ?? null) : null
  const thread = body?.bundle?.thread ?? null
  const expectedHttp = spec ? spec.httpStatus : null
  return {
    status,
    httpStatus: Number.isFinite(httpStatus) ? httpStatus : null,
    kind: spec ? spec.kind : 'unknown',
    expectedHttp,
    consistent: expectedHttp !== null && httpStatus === expectedHttp,
    threadId: thread?.id ?? null,
    threadRevision: Number.isFinite(thread?.revision) ? thread.revision : null,
    sourceRef: thread?.sourceRef ?? null,
    noteId: thread?.noteId ?? null,
  }
}

function sameSourceIdentity(a, b) {
  if (!a || !b) return false
  return (
    (a.documentId ?? null) === (b.documentId ?? null) &&
    (a.learningUnitId ?? null) === (b.learningUnitId ?? null) &&
    (a.chunkId ?? null) === (b.chunkId ?? null)
  )
}

function sameSourceVersion(a, b) {
  return (a?.contentRevisionId ?? null) === (b?.contentRevisionId ?? null)
}

// The receipt is what the call said; the read-back is what is actually stored.
// Both have to name the same thread, the same frozen source revision and the
// same version, and the unit must own exactly one thread — a second thread for
// the same unit would be a duplicate archive, so it is a failed run even when
// the page looked usable.
export function verifyThreadIdentity({
  receipt = null,
  readBack = null,
  expectedSource = null,
  unitThreadIds = null,
  expectedThreadId = null,
  requireReceipt = true,
} = {}) {
  const problems = []
  const thread = readBack?.thread ?? null

  if (requireReceipt) {
    if (!receipt) problems.push('missing-receipt')
    else {
      if (receipt.kind === 'unknown') problems.push('receipt-unclassified')
      if (receipt.consistent !== true) problems.push('receipt-http-mismatch')
      if (!receipt.threadId) problems.push('receipt-thread-missing')
    }
  } else if (receipt) {
    if (receipt.kind === 'unknown') problems.push('receipt-unclassified')
    if (receipt.consistent !== true) problems.push('receipt-http-mismatch')
  }

  if (!thread) {
    problems.push('thread-readback-missing')
    return {
      ok: false,
      problems,
      threadId: null,
      sourceBound: false,
      versionBound: false,
      singleThread: false,
      unitThreadCount: Array.isArray(unitThreadIds) ? unitThreadIds.length : null,
    }
  }

  if (expectedThreadId && thread.id !== expectedThreadId) problems.push('thread-id-mismatch')
  if (receipt && receipt.threadId && thread.id !== receipt.threadId) problems.push('thread-id-mismatch')
  if (receipt && receipt.threadRevision !== null && thread.revision !== receipt.threadRevision) {
    problems.push('thread-revision-changed')
  }
  if (receipt?.sourceRef && thread.sourceRef && !sameSourceIdentity(receipt.sourceRef, thread.sourceRef)) {
    problems.push('source-binding-mismatch')
  }
  if (receipt?.sourceRef && thread.sourceRef && !sameSourceVersion(receipt.sourceRef, thread.sourceRef)) {
    problems.push('source-version-changed')
  }

  let sourceBound = true
  let versionBound = true
  if (expectedSource) {
    const bound =
      thread.sourceRef?.documentId === expectedSource.documentId &&
      thread.sourceRef?.learningUnitId === expectedSource.learningUnitId
    if (!bound) {
      sourceBound = false
      problems.push('source-binding-mismatch')
    }
    if (expectedSource.contentRevisionId !== undefined) {
      const versionOk = sameSourceVersion(thread.sourceRef, expectedSource)
      if (!versionOk) {
        versionBound = false
        problems.push('source-version-changed')
      }
    }
  }

  let singleThread = null
  if (Array.isArray(unitThreadIds)) {
    const ids = unitThreadIds.filter((id) => typeof id === 'string' && id)
    singleThread = ids.length === 1 && ids[0] === thread.id
    if (ids.length > 1) problems.push('duplicate-unit-thread')
    else if (ids.length === 0) problems.push('unit-thread-missing')
    else if (ids[0] !== thread.id) problems.push('unit-thread-mismatch')
  }

  return {
    ok: problems.length === 0,
    problems,
    threadId: thread.id,
    sourceBound,
    versionBound,
    singleThread,
    unitThreadCount: Array.isArray(unitThreadIds) ? unitThreadIds.length : null,
    sourceRef: thread.sourceRef ?? null,
    threadRevision: thread.revision ?? null,
    noteId: thread.noteId ?? null,
  }
}

// The note pane's own save marker text (ThreadPitfallNotesPane SaveStatus).
// Matching the product copy is a seam, not a product fact: an unknown text is
// null and never counted as saved.
export function normalizeSaveStatus(text) {
  const value = String(text ?? '').trim()
  if (value === '已自动保存') return 'saved'
  if (value === '保存中…') return 'saving'
  if (value === '有未保存更改' || value === '已从本地恢复未保存草稿') return 'dirty'
  if (value === '未写') return 'empty'
  return null
}

// A note is editable only when the real typed text is in the editor, the server
// read-back contains it, the note revision advanced (an actual write, not a
// no-op) and the pane is showing its own saved state. DOM presence or a dirty
// local draft alone is not editable.
export function judgeNoteEdit({
  typedText = '',
  editorBefore = '',
  editorAfter = '',
  savedBody = null,
  revisionBefore = null,
  revisionAfter = null,
  saveStatusText = null,
} = {}) {
  const marker = normaliseBodyText(typedText)
  const reasons = []
  if (!marker) reasons.push('no-typed-text')
  const editorNow = normaliseBodyText(editorAfter)
  const editorBeforeNorm = normaliseBodyText(editorBefore)
  if (marker && !editorNow.includes(marker)) reasons.push('editor-missing-typed-text')
  if (marker && editorBeforeNorm === editorNow) reasons.push('editor-unchanged')
  if (savedBody === null || savedBody === undefined) reasons.push('no-readback-body')
  else if (marker && !normaliseBodyText(savedBody).includes(marker)) reasons.push('not-persisted')
  if (!Number.isFinite(revisionBefore) || !Number.isFinite(revisionAfter)) {
    reasons.push('revision-missing')
  } else if (!(revisionAfter > revisionBefore)) {
    reasons.push('revision-unchanged')
  }
  const saveState = normalizeSaveStatus(saveStatusText)
  if (saveState !== 'saved') reasons.push('not-saved')
  return {
    editable: reasons.length === 0,
    reasons: [...new Set(reasons)],
    saveState,
    markerPresentInEditor: marker ? editorNow.includes(marker) : false,
    markerPresentInReadBack:
      marker && savedBody !== null && savedBody !== undefined
        ? normaliseBodyText(savedBody).includes(marker)
        : false,
    revisionBefore: Number.isFinite(revisionBefore) ? revisionBefore : null,
    revisionAfter: Number.isFinite(revisionAfter) ? revisionAfter : null,
  }
}

// Reopening a thread resumes the previous work: the thread route is that
// thread, the saved note body is back in the editor, and — when a previous
// visit in the same browser context had chosen a workbench view — that view is
// restored before any press. A cold sample has no previous view to restore, so
// `viewRestored` is null, never a fake pass.
export function judgeResumeState({
  expectedView = null,
  observedView = null,
  expectedThreadId = null,
  observedThreadId = null,
  marker = '',
  editorBody = null,
} = {}) {
  const reasons = []
  if (expectedThreadId && observedThreadId !== expectedThreadId) {
    reasons.push('thread-route-mismatch')
  }
  const markerNorm = normaliseBodyText(marker)
  if (!markerNorm) reasons.push('no-resume-marker')
  else if (editorBody === null || editorBody === undefined) reasons.push('note-editor-absent')
  else if (!normaliseBodyText(editorBody).includes(markerNorm)) {
    reasons.push('saved-note-not-restored')
  }
  let viewRestored = null
  if (expectedView) {
    viewRestored = observedView === expectedView
    if (!viewRestored) reasons.push('view-not-restored')
  }
  return {
    restored: reasons.length === 0,
    reasons,
    viewRestored,
    expectedView,
    observedView,
  }
}

// Every write the app makes during a run must be one this scenario intends:
// the 开始学习 open (exactly once, only when the journey pressed 开始学习) and
// autosave PUTs to the thread's own note. Anything else is unexpected and the
// run fails instead of being summed into a time. A second open-unit write is a
// duplicate archive attempt even if both returned the same thread.
export function classifyWrites({
  writes = [],
  allowOpenUnit = false,
  requireOpenUnit = false,
  noteId = null,
} = {}) {
  const expected = []
  const unexpected = []
  let openUnitCount = 0
  let noteSaveCount = 0
  for (const write of writes) {
    const method = String(write?.method ?? '').toUpperCase()
    const path = String(write?.path ?? '').split('?')[0]
    if (method === 'POST' && path === '/api/study-threads/open-unit') {
      openUnitCount += 1
      if (allowOpenUnit) expected.push(write)
      else unexpected.push(write)
      continue
    }
    if (noteId && method === 'PUT' && path === `/api/notes/${noteId}`) {
      noteSaveCount += 1
      expected.push(write)
      continue
    }
    if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') continue
    unexpected.push(write)
  }
  const problems = []
  if (openUnitCount > 1) problems.push('duplicate-open-unit-write')
  if (requireOpenUnit && openUnitCount === 0) problems.push('missing-open-unit-write')
  if (unexpected.length > 0) problems.push('unexpected-app-write')
  return {
    expected,
    unexpected,
    problems,
    openUnitCount,
    noteSaveCount,
    duplicateOpenUnit: openUnitCount > 1,
  }
}

// The learner's own choice is the trusted press; everything the page did before
// it (load, data, render) is the `before` half and everything after the press
// until the target is met is the `after` half. Both come from the page clock;
// a missing mark is null, never 0, and different clocks are never subtracted.
export function choiceTiming({ installedAtMs, activationMs, satisfiedMs } = {}) {
  const clock = CLOCKS.page.id
  const before = markDurationMs({ atMs: installedAtMs, clock }, { atMs: activationMs, clock })
  const after = markDurationMs({ atMs: activationMs, clock }, { atMs: satisfiedMs, clock })
  return {
    clock,
    installedAtMs: Number.isFinite(installedAtMs) ? installedAtMs : null,
    activationMs: Number.isFinite(activationMs) ? activationMs : null,
    satisfiedMs: Number.isFinite(satisfiedMs) ? satisfiedMs : null,
    beforeChoiceMs: before.valueMs,
    afterChoiceMs: after.valueMs,
    beforeChoice: before,
    afterChoice: after,
  }
}

export function scenarioExpectations(scenario, entry = null) {
  switch (scenario) {
    case 'first-create':
      return { receiptKind: 'created', allowOpenUnit: true, requireOpenUnit: true, needsReceipt: true }
    case 'reopen':
      return { receiptKind: 'reused', allowOpenUnit: true, requireOpenUnit: true, needsReceipt: true }
    case 'source-reading':
      return entry === 'click'
        ? { receiptKind: 'reused', allowOpenUnit: true, requireOpenUnit: true, needsReceipt: true }
        : { receiptKind: null, allowOpenUnit: false, requireOpenUnit: false, needsReceipt: false }
    case 'resume':
    case 'note-edit':
      return { receiptKind: null, allowOpenUnit: false, requireOpenUnit: false, needsReceipt: false }
    default:
      return { receiptKind: null, allowOpenUnit: false, requireOpenUnit: false, needsReceipt: false }
  }
}

function pressKindFor(scenario, entry) {
  if (scenario === 'resume') return 'resumeLink'
  if (scenario === 'note-edit') return 'workbenchView'
  if (scenario === 'source-reading' && entry === 'direct') return 'openSource'
  return 'startStudy'
}

// The marks for a press that navigates from a list into the thread workbench:
// what the page acknowledged and when the title/container/route existed.
function navigationMarks(samples, press) {
  if (!press) return null
  const at = press.atMs
  const clock = CLOCKS.page.id
  const firstMs = (predicate) => {
    for (const sample of samples) {
      if (sample.tMs < at) continue
      if (predicate(sample)) return sample.tMs
    }
    return null
  }
  const since = (to) =>
    Number.isFinite(to)
      ? markDurationMs({ atMs: at, clock }, { atMs: to, clock }).valueMs
      : null
  const feedbackAt = firstMs(
    (sample) =>
      sample.chrome?.threadRoute === true ||
      sample.chrome?.title === true ||
      sample.chrome?.workbenchBody === true,
  )
  return {
    activation: { atMs: at, clock, type: press.type, key: press.key },
    feedbackMs: since(feedbackAt),
    titleMs: since(firstMs((sample) => sample.chrome?.title === true)),
    containerMs: since(firstMs((sample) => sample.chrome?.workbenchBody === true)),
    actionEffectiveMs: since(firstMs((sample) => sample.chrome?.threadRoute === true)),
  }
}

function firstSatisfiedAt(samples, activationMs) {
  if (!Number.isFinite(activationMs)) return null
  const sample = samples.find((item) => item.tMs >= activationMs && item.taskSatisfied === true)
  return sample ? sample.tMs : null
}

// Build one LC-02 scenario report. The LC-01 field names keep their meanings;
// the scenario's own verdict (receipt, identity, note, resume, writes,
// choiceTiming) is attached beside them, and any failed verification turns the
// outcome into FAILED so a changed version or a duplicate thread can never be
// reported as ready.
export function buildStartLearningReport({
  scenario,
  temperature = 'cold',
  entry = null,
  snapshot = null,
  expected = [],
  deadlineMs = null,
  pageErrors = [],
  networkErrors = [],
  httpErrors = [],
  receipt = null,
  readBack = null,
  unitThreadIds = null,
  unitThreadIdsBefore = null,
  expectedSource = null,
  expectedThreadId = null,
  noteEdit = null,
  noteInputAtMs = null,
  noteSavedAtMs = null,
  resumeObserved = null,
  resumeMarker = '',
  resumeExpectedView = null,
  writes = [],
  noteId = null,
  targetSatisfiedAtMs = null,
  externalRequests = [],
} = {}) {
  const body = snapshot ?? { installedAt: 0, frames: [], activations: [] }
  const samples = framesToSamples(body.frames ?? [], expected)
  const activations = body.activations ?? []
  const pressKind = pressKindFor(scenario, entry)
  const expectations = scenarioExpectations(scenario, entry)
  const readingScenario = scenario !== 'resume' && scenario !== 'note-edit'

  const press = pickActivation(activations, pressKind)
  const openSourcePress = pickActivation(activations, 'openSource')
  const activationMs = press ? press.atMs : null
  const untilMs = Number.isFinite(deadlineMs)
    ? deadlineMs
    : (samples[samples.length - 1]?.tMs ?? body.installedAt ?? null)

  const marks = {
    startStudy: pressKind === 'startStudy' ? pressMarks(samples, press, 'startStudy') : null,
    openSource: pressMarks(samples, openSourcePress, 'openSource'),
  }
  if (scenario === 'resume') marks.resumeLink = navigationMarks(samples, press)

  // Reading scenarios measure their own target from the frames; resume and
  // note-edit report the instant the driver confirmed their target on the page
  // clock, because neither is the source body being readable.
  const readingTargetAtMs = readingScenario ? firstSatisfiedAt(samples, activationMs) : null
  const targetAtMs = readingScenario
    ? readingTargetAtMs
    : Number.isFinite(targetSatisfiedAtMs)
      ? targetSatisfiedAtMs
      : null

  const error =
    pageErrors.length > 0
      ? { kind: 'page-error', message: pageErrors[0] }
      : networkErrors.length > 0
        ? { kind: 'network-error', message: JSON.stringify(networkErrors[0]) }
        : httpErrors.length > 0
          ? { kind: 'http-error', message: JSON.stringify(httpErrors[0]) }
          : body.probeError
            ? { kind: 'probe-error', message: body.probeError }
            : null

  let outcome = classifyOutcome({
    activationMs,
    cancelled: Boolean(body.cancelReason),
    error,
    targetSatisfiedAtMs: targetAtMs,
    deadlineAtMs: Number.isFinite(untilMs) ? untilMs : null,
  })

  const activationToSatisfied =
    Number.isFinite(activationMs) && Number.isFinite(targetAtMs)
      ? markDurationMs(
          { atMs: activationMs, clock: CLOCKS.page.id },
          { atMs: targetAtMs, clock: CLOCKS.page.id },
        )
      : { valueMs: null, clock: CLOCKS.page.id, mixedClock: false, reason: outcome.reason }

  const sourcePresses = activations.filter(
    (event) => isTrustedActivation(event) && event.onSourceToggle === true,
  )
  const attemptStartsMs = [
    ...new Set([activationMs, ...sourcePresses.map((event) => event.atMs)]),
  ]
    .filter((t) => Number.isFinite(t))
    .sort((a, b) => a - b)
  const account =
    readingScenario && Number.isFinite(activationMs) && Number.isFinite(untilMs)
      ? buildBlockingAccount({ samples, activationMs, untilMs, attemptStartsMs })
      : null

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

  const capabilities = aggregateCapabilities(samples)
  const last = samples[samples.length - 1] ?? null

  const problems = []
  const receiptCheck = receipt ?? null

  // Every LC-02 scenario reads its thread back; the open-unit scenarios also
  // need the receipt the call actually returned.
  const identity = verifyThreadIdentity({
    receipt: receiptCheck,
    readBack,
    expectedSource,
    unitThreadIds,
    expectedThreadId,
    requireReceipt: expectations.needsReceipt,
  })
  if (!identity.ok) problems.push(...identity.problems)
  if (expectations.receiptKind && receiptCheck?.kind !== expectations.receiptKind) {
    problems.push(`expected-${expectations.receiptKind}-receipt`)
  }

  if (Array.isArray(unitThreadIdsBefore)) {
    const before = unitThreadIdsBefore.filter((id) => typeof id === 'string' && id)
    if (scenario === 'first-create' && before.length > 0) {
      problems.push('target-thread-preexisting')
    }
    const expectsExisting = scenario === 'reopen' || (scenario === 'source-reading' && entry === 'click')
    if (
      expectsExisting &&
      expectedThreadId &&
      !(before.length === 1 && before[0] === expectedThreadId)
    ) {
      problems.push('existing-thread-not-found-before-press')
    }
  }

  const writeCheck = classifyWrites({
    writes,
    allowOpenUnit: expectations.allowOpenUnit,
    requireOpenUnit: expectations.requireOpenUnit,
    noteId: noteId ?? identity?.noteId ?? receiptCheck?.noteId ?? null,
  })
  if (writeCheck.problems.length > 0) problems.push(...writeCheck.problems)
  if (externalRequests.length > 0) problems.push('external-request')

  let note = null
  if (scenario === 'note-edit') {
    note = judgeNoteEdit({
      typedText: noteEdit?.typedText ?? '',
      editorBefore: noteEdit?.editorBefore ?? '',
      editorAfter: noteEdit?.editorAfter ?? '',
      savedBody: noteEdit?.savedBody ?? null,
      revisionBefore: noteEdit?.revisionBefore ?? null,
      revisionAfter: noteEdit?.revisionAfter ?? null,
      saveStatusText: noteEdit?.saveStatusText ?? null,
    })
    if (!note.editable) problems.push(...note.reasons.map((reason) => `note-${reason}`))
  }

  let resume = null
  if (scenario === 'resume') {
    resume = judgeResumeState({
      expectedView: resumeExpectedView,
      observedView: resumeObserved?.view ?? null,
      expectedThreadId,
      observedThreadId: resumeObserved?.threadId ?? null,
      marker: resumeMarker,
      editorBody: resumeObserved?.editorBody ?? null,
    })
    if (!resume.restored) problems.push(...resume.reasons.map((reason) => `resume-${reason}`))
  }

  if (problems.length > 0 && outcome.kind !== 'FAILED') {
    const unique = [...new Set(problems)]
    outcome = {
      kind: 'FAILED',
      reason: unique[0],
      atMs: null,
      message: JSON.stringify(unique),
    }
  }

  const inputToSaved =
    Number.isFinite(noteInputAtMs) && Number.isFinite(noteSavedAtMs)
      ? markDurationMs(
          { atMs: noteInputAtMs, clock: CLOCKS.page.id },
          { atMs: noteSavedAtMs, clock: CLOCKS.page.id },
        ).valueMs
      : null
  const noteTimings =
    scenario === 'note-edit'
      ? {
          inputAtMs: Number.isFinite(noteInputAtMs) ? noteInputAtMs : null,
          savedAtMs: Number.isFinite(noteSavedAtMs) ? noteSavedAtMs : null,
          inputToSavedMs: inputToSaved,
        }
      : null

  return {
    scenario,
    temperature,
    entry,
    pressKind,
    press,
    openSourcePress,
    marks,
    clocks: {
      samples: CLOCKS.page.id,
      activation: CLOCKS.page.id,
      correlationOnly: CLOCKS.wall.id,
    },
    activationToSatisfiedMs: activationToSatisfied.valueMs,
    activationToSatisfied,
    outcome,
    account,
    final: last
      ? { reading: last.reading, action: last.action, chrome: last.chrome }
      : null,
    capabilities,
    diagnostics: {
      pageErrors,
      networkErrors,
      httpErrors,
      probeError: body.probeError ?? null,
      cancelled: body.cancelReason ?? null,
      externalRequests,
    },
    satisfiedSpans,
    reblockCount: satisfiedSpans.length > 1 ? satisfiedSpans.length - 1 : 0,
    sampleCount: samples.length,
    expected: expected.map(normaliseBodyText),
    receipt: receiptCheck,
    identity,
    writes: writeCheck,
    note,
    noteTimings,
    resume,
    choiceTiming: choiceTiming({
      installedAtMs: body.installedAt ?? null,
      activationMs,
      satisfiedMs: outcome.kind === 'SATISFIED' ? outcome.atMs : null,
    }),
    verificationProblems: [...new Set(problems)],
  }
}

function numericRange(values) {
  const picked = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b)
  if (picked.length === 0) return { min: null, median: null, max: null, all: [] }
  return {
    min: picked[0],
    median: picked[Math.floor(picked.length / 2)],
    max: picked[picked.length - 1],
    all: picked,
  }
}

// Summary of a series of LC-02 runs, kept apart by scenario and temperature: a
// cold and a warm sample are different conditions and are never averaged
// together, and any missing run, failed outcome or failed verification refuses
// the performance claim while keeping every raw sample on disk.
export function summariseStartLearning({ runs = [], meta = {} } = {}) {
  const groups = new Map()
  const missing = []
  for (const entry of runs) {
    const key = `${entry.scenario}/${entry.temperature}`
    if (!groups.has(key)) {
      groups.set(key, { scenario: entry.scenario, temperature: entry.temperature, entries: [] })
    }
    const group = groups.get(key)
    group.entries.push(entry)
    if (!entry.report) missing.push(entry.path ?? key)
  }

  const scenarios = {}
  const failures = []
  for (const group of groups.values()) {
    const reports = group.entries.map((entry) => entry.report).filter(Boolean)
    const summary = summariseReports(reports)
    const receiptKinds = {}
    for (const report of reports) {
      const kind = report.receipt?.kind ?? 'none'
      receiptKinds[kind] = (receiptKinds[kind] ?? 0) + 1
    }
    const choiceBefore = numericRange(reports.map((report) => report.choiceTiming?.beforeChoiceMs))
    const choiceAfter = numericRange(reports.map((report) => report.choiceTiming?.afterChoiceMs))
    const noteInputToSaved = numericRange(
      reports.map((report) => report.noteTimings?.inputToSavedMs),
    )
    scenarios[group.scenario] ??= {}
    scenarios[group.scenario][group.temperature] = {
      ...summary,
      planned: group.entries.length,
      runs: group.entries.length,
      measured: reports.length,
      missing: group.entries.length - reports.length,
      receiptKinds,
      identityOk: reports.filter((report) => report.identity?.ok === true).length,
      identityVersionBound: reports.filter((report) => report.identity?.versionBound === true).length,
      singleThread: reports.filter((report) => report.identity?.singleThread === true).length,
      noteEditable: reports.filter((report) => report.note?.editable === true).length,
      resumeRestored: reports.filter((report) => report.resume?.restored === true).length,
      viewRestored: reports.filter((report) => report.resume?.viewRestored === true).length,
      unexpectedWrites: reports.reduce(
        (sum, report) => sum + (report.writes?.unexpected?.length ?? 0),
        0,
      ),
      duplicateThreadWrites: reports.filter((report) => report.writes?.duplicateOpenUnit === true)
        .length,
      choiceBeforeMs: choiceBefore,
      choiceAfterMs: choiceAfter,
      noteInputToSavedMs: noteInputToSaved,
    }
    group.entries.forEach((entry, index) => {
      const report = entry.report
      if (!report) {
        failures.push({
          scenario: group.scenario,
          temperature: group.temperature,
          run: entry.run ?? index + 1,
          reason: 'missing-report',
        })
        return
      }
      if (report.outcome.kind !== 'SATISFIED') {
        failures.push({
          scenario: group.scenario,
          temperature: group.temperature,
          run: entry.run ?? index + 1,
          reason: report.outcome.reason,
          kind: report.outcome.kind,
        })
      } else if (report.verificationProblems?.length > 0) {
        failures.push({
          scenario: group.scenario,
          temperature: group.temperature,
          run: entry.run ?? index + 1,
          reason: report.verificationProblems[0],
        })
      }
    })
  }

  const reports = runs.map((entry) => entry.report).filter(Boolean)
  const performanceClaim =
    runs.length > 0 &&
    missing.length === 0 &&
    reports.length === runs.length &&
    reports.every(
      (report) => report.outcome.kind === 'SATISFIED' && report.verificationProblems.length === 0,
    )

  return {
    schemaVersion: 1,
    issue: 1242,
    ...meta,
    runs: runs.length,
    missingRuns: missing,
    failures,
    scenarios,
    performanceClaim,
  }
}
