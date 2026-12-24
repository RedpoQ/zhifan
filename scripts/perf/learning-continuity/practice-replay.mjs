// Replay of one practice-pack probe snapshot into the LC-04 report (#1244).
//
// Every duration comes from the page's own performance.now() clock. The report
// keeps the preview, the answer input and the formal submission in separate
// stages and labels a stage the run never saw instead of writing zero.
import {
  CLOCKS,
  buildBlockingAccount,
  isTrustedActivation,
  markDurationMs,
} from './timeline.mjs'
import {
  PRACTICE_STAGES,
  evaluatePracticeScene,
} from './practice-observe.mjs'

const PAGE = CLOCKS.page.id

function duration(fromMs, toMs) {
  if (!Number.isFinite(fromMs) || !Number.isFinite(toMs)) return null
  return markDurationMs(
    { atMs: fromMs, clock: PAGE },
    { atMs: toMs, clock: PAGE },
  ).valueMs
}

export function pickPracticeActivation(activations = [], kind) {
  const trusted = activations.filter((event) => isTrustedActivation(event))
  const predicate =
    kind === 'generate'
      ? (event) => event.practiceGenerate === true
      : kind === 'submit'
        ? (event) => event.practiceSubmit === true
        : kind === 'option'
          ? (event) => event.practiceOption === true
          : kind === 'cancel'
            ? (event) => event.practiceCancel === true
            : kind === 'hint'
              ? (event) => event.practiceHint === true
              : () => false
  const match = trusted.find(predicate)
  return match
    ? {
        atMs: match.atMs,
        clock: PAGE,
        type: match.type,
        key: match.optionKey ?? null,
        practiceAction: match.practiceGenerateKind ?? kind,
      }
    : null
}

export function framesToPracticeSamples(frames = [], { forbiddenTexts = [] } = {}) {
  const samples = []
  let carried = null
  for (const frame of frames) {
    if (frame.facts) carried = frame.facts
    if (!carried || !carried.practiceScene) continue
    const judged = evaluatePracticeScene(carried.practiceScene, { forbiddenTexts })
    samples.push({
      tMs: frame.tMs,
      ...judged,
      scene: carried.practiceScene,
      cause: judged.reason ?? 'practice-unobserved',
    })
  }
  return samples
}

function firstAt(samples, fromMs, predicate) {
  for (const sample of samples) {
    if (!Number.isFinite(sample.tMs) || sample.tMs < fromMs) continue
    if (predicate(sample)) return sample
  }
  return null
}

function previewDetails(samples) {
  const prompts = []
  let firstSeenAtMs = null
  let lastSeenAtMs = null
  let withdrawnAtMs = null
  let resetObserved = false
  let sawPreview = false
  let sawAbsentWhileGenerating = false
  for (const sample of samples) {
    const present = sample.preview?.present === true
    if (present) {
      sawPreview = true
      if (firstSeenAtMs === null) firstSeenAtMs = sample.tMs
      lastSeenAtMs = sample.tMs
      const prompt = String(sample.preview.prompt ?? '').trim()
      if (prompt && !prompts.includes(prompt)) prompts.push(prompt)
      if (sawAbsentWhileGenerating) resetObserved = true
    } else if (sawPreview) {
      if (withdrawnAtMs === null) withdrawnAtMs = sample.tMs
      if (sample.generating) sawAbsentWhileGenerating = true
    }
  }
  if (prompts.length > 1) resetObserved = true
  return {
    previewWithdrawn: sawPreview && withdrawnAtMs !== null,
    previewFirstSeenAtMs: firstSeenAtMs,
    previewLastSeenAtMs: lastSeenAtMs,
    previewWithdrawnAtMs: withdrawnAtMs,
    previewPrompts: prompts,
    previewCount: prompts.length,
    previewResetObserved: resetObserved,
  }
}

function aggregatePracticeCapabilities(samples) {
  const definitions = [
    {
      name: 'practice_preview',
      stateOf: (sample) =>
        sample.preview?.present
          ? sample.preview.thinkable
            ? 'available'
            : 'blocked'
          : null,
    },
    {
      name: 'practice_generation',
      stateOf: (sample) =>
        sample.formalPresent
          ? 'available'
          : sample.modelBlocked || sample.generationFailed
            ? 'blocked'
            : null,
    },
    {
      name: 'practice_formal_answer',
      stateOf: (sample) =>
        sample.formallyAnswerable
          ? 'available'
          : sample.formalPresent || sample.modelBlocked || sample.generationFailed
            ? 'blocked'
            : null,
    },
    {
      name: 'practice_receipt',
      stateOf: (sample) =>
        sample.receiptPresent
          ? 'available'
          : sample.submitFailurePresent
            ? 'blocked'
            : null,
    },
  ]
  const states = {}
  const decided = []
  const undecided = []
  for (const definition of definitions) {
    const observedStates = []
    let chosen = null
    for (const sample of samples) {
      const state = definition.stateOf(sample)
      if (!state) continue
      if (!observedStates.includes(state)) observedStates.push(state)
      if (state === 'available') chosen = { state, reason: sample.reason }
      else if (!chosen && state === 'blocked') chosen = { state, reason: sample.reason }
    }
    const determinate = observedStates.some(
      (state) => state === 'available' || state === 'blocked',
    )
    states[definition.name] = {
      state: chosen?.state ?? 'unobserved',
      reason: chosen?.reason ?? null,
      observedStates,
    }
    if (determinate) decided.push(definition.name)
    else undecided.push(definition.name)
  }
  return { decided, undecided, states }
}

const ALLOWED_WRITE_PATHS = [
  /^\/api\/study-threads\/[^/]+\/practice-pack\/sessions$/,
  /^\/api\/study-threads\/[^/]+\/practice-pack\/sessions\/[^/]+\/cancel$/,
  /^\/api\/study-threads\/[^/]+\/practice-pack\/items\/[^/]+\/submit$/,
]

function isAllowedWrite(item) {
  return item.method === 'POST' && ALLOWED_WRITE_PATHS.some((pattern) => pattern.test(item.path))
}

function uniqueOrdered(values) {
  const seen = []
  for (const value of values) {
    if (value !== null && value !== undefined && !seen.includes(value)) seen.push(value)
  }
  return seen
}

function makeStage(name, atMs, activationMs, extras = {}) {
  const observed = Number.isFinite(atMs)
  return {
    stage: name,
    observed,
    atMs: observed ? atMs : null,
    sinceActivationMs: observed ? duration(activationMs, atMs) : null,
    ...extras,
  }
}

export function buildPracticeReport({
  snapshot = {},
  forbiddenTexts = [],
  preExistingPack = false,
  deadlineMs = null,
  pageErrors = [],
  networkErrors = [],
  httpErrors = [],
  apiRequests = null,
  externalRequests = null,
  journeyError = null,
}) {
  const samples = framesToPracticeSamples(snapshot.frames ?? [], { forbiddenTexts })
  const activation = pickPracticeActivation(snapshot.activations ?? [], 'generate')
  const submitPress =
    pickPracticeActivation(snapshot.activations ?? [], 'submit') ??
    pickPracticeActivation(snapshot.activations ?? [], 'option')
  const cancelPress = pickPracticeActivation(snapshot.activations ?? [], 'cancel')
  const hintPress = pickPracticeActivation(snapshot.activations ?? [], 'hint')
  const activationMs = activation?.atMs ?? null
  const startedAt = samples[0]?.tMs ?? snapshot.installedAt ?? null
  const untilMs = Number.isFinite(deadlineMs)
    ? deadlineMs
    : (samples[samples.length - 1]?.tMs ?? startedAt)

  // A pre-existing old pack is answerable before the click; it must not be read
  // as the new stage. Start the new-stage window at the first frame that shows
  // this attempt's generation work.
  let replayStartMs = activationMs
  if (preExistingPack && Number.isFinite(activationMs)) {
    const started = firstAt(
      samples,
      activationMs,
      (sample) =>
        sample.generating ||
        sample.preview?.present === true ||
        sample.modelBlocked ||
        sample.generationFailed ||
        sample.cancelRequested ||
        sample.scene?.regenerating === true,
    )
    if (started) replayStartMs = started.tMs
  }

  const thinkableSample = Number.isFinite(replayStartMs)
    ? firstAt(samples, replayStartMs, (sample) =>
        preExistingPack ? sample.thinkableSource === 'preview' : sample.thinkable,
      )
    : null
  const inputtableSample = Number.isFinite(replayStartMs)
    ? firstAt(samples, replayStartMs, (sample) => sample.inputtable)
    : null
  const formallyAnswerableSample = Number.isFinite(replayStartMs)
    ? firstAt(samples, replayStartMs, (sample) => sample.formallyAnswerable)
    : null
  const receiptStartMs = Number.isFinite(submitPress?.atMs)
    ? submitPress.atMs
    : replayStartMs
  const receiptSample = Number.isFinite(receiptStartMs)
    ? firstAt(samples, receiptStartMs, (sample) => sample.receiptPresent)
    : null

  const readback = snapshot.meta?.readback ?? null
  const readbackAtMs = Number.isFinite(readback?.atMs) ? readback.atMs : null
  const readbackObserved = readbackAtMs !== null
  const readbackVerified = readbackObserved ? readback.verified === true : null
  const session = snapshot.meta?.session ?? null
  const sessionState = session?.state ?? null

  const afterActivation = Number.isFinite(activationMs)
    ? samples.filter((sample) => sample.tMs >= activationMs)
    : samples
  const modelBlockedSample = afterActivation.find((sample) => sample.modelBlocked) ?? null
  const generationFailedSample =
    afterActivation.find((sample) => sample.generationFailed) ?? null
  const receiptObservedAny = afterActivation.some((sample) => sample.receiptPresent)
  const cancelRequestedAny =
    cancelPress !== null ||
    afterActivation.some((sample) => sample.cancelRequested)
  const previewDetailsResult = previewDetails(afterActivation)

  const modelReason = modelBlockedSample?.modelReason ?? null
  const failureText = generationFailedSample?.failureText ?? null
  let terminalKind = 'unsettled'
  if (sessionState === 'cancelled') terminalKind = 'cancelled'
  else if (modelBlockedSample) terminalKind = 'model-blocked'
  else if (sessionState === 'interrupted') terminalKind = 'interrupted'
  else if (sessionState === 'failed' && generationFailedSample) terminalKind = 'generation-failed'
  else if (generationFailedSample && !receiptObservedAny) terminalKind = 'generation-failed'
  else if (receiptObservedAny) terminalKind = 'submitted'
  else if (cancelRequestedAny) terminalKind = 'cancelled'
  else if (sessionState === 'completed') terminalKind = 'completed-no-receipt'
  else if (afterActivation.some((sample) => sample.generationFailed)) {
    terminalKind = 'generation-failed'
  } else if (afterActivation.some((sample) => sample.generating)) terminalKind = 'generating'
  const terminal = {
    kind: terminalKind,
    modelReason,
    failureText,
    cancelRequested: cancelRequestedAny,
    sessionState,
    sessionErrorCode: session?.errorCode ?? null,
    sessionErrorReason: session?.errorReason ?? null,
    generationFailedObserved: generationFailedSample !== null,
    receiptObserved: receiptObservedAny,
  }

  const terminalMissingReason = (base) => {
    if (modelBlockedSample) return `model-blocked:${modelReason || 'unknown'}`
    if (generationFailedSample && !receiptObservedAny) return 'practice-failure'
    if (sessionState === 'cancelled' || terminalKind === 'cancelled') return 'practice-cancelled'
    return base
  }

  const stages = {
    click: makeStage('click', activationMs, activationMs, {
      reason: Number.isFinite(activationMs)
        ? null
        : terminalMissingReason('no-trusted-activation'),
      sinceActivationMs: Number.isFinite(activationMs) ? 0 : null,
    }),
    thinkable: makeStage('thinkable', thinkableSample?.tMs ?? null, activationMs, {
      reason: thinkableSample ? null : terminalMissingReason('thinkable-not-observed'),
      source: thinkableSample?.thinkableSource ?? null,
    }),
    inputtable: makeStage('inputtable', inputtableSample?.tMs ?? null, activationMs, {
      reason: inputtableSample ? null : terminalMissingReason('not-inputtable'),
    }),
    formallyAnswerable: makeStage(
      'formallyAnswerable',
      formallyAnswerableSample?.tMs ?? null,
      activationMs,
      {
        reason: formallyAnswerableSample
          ? null
          : terminalMissingReason('not-formally-answerable'),
      },
    ),
    submitReceipt: makeStage('submitReceipt', receiptSample?.tMs ?? null, activationMs, {
      reason: receiptSample ? null : terminalMissingReason('no-formal-receipt'),
      sinceSubmitPressMs: receiptSample
        ? duration(submitPress?.atMs ?? null, receiptSample.tMs)
        : null,
    }),
    readback: makeStage('readback', readbackAtMs, activationMs, {
      reason: readbackObserved ? null : terminalMissingReason('no-readback'),
      sinceReceiptMs: readbackObserved
        ? duration(receiptSample?.tMs ?? null, readbackAtMs)
        : null,
      verified: readbackVerified,
    }),
  }
  const missingStages = []
  for (const stage of PRACTICE_STAGES) {
    if (!stages[stage].observed) {
      missingStages.push({ stage, reason: stages[stage].reason })
    }
  }

  const marks = {
    activation: activation
      ? { atMs: activation.atMs, clock: PAGE, type: activation.type, practiceAction: activation.practiceAction }
      : null,
    submitPress: submitPress
      ? { atMs: submitPress.atMs, clock: PAGE, type: submitPress.type, key: submitPress.key }
      : null,
    cancelPress: cancelPress
      ? { atMs: cancelPress.atMs, clock: PAGE, type: cancelPress.type }
      : null,
    hintPress: hintPress
      ? { atMs: hintPress.atMs, clock: PAGE, type: hintPress.type }
      : null,
    thinkableMs: stages.thinkable.sinceActivationMs,
    inputtableMs: stages.inputtable.sinceActivationMs,
    formallyAnswerableMs: stages.formallyAnswerable.sinceActivationMs,
    submitReceiptMs: stages.submitReceipt.sinceActivationMs,
    submitReceiptFromSubmitMs: stages.submitReceipt.sinceSubmitPressMs,
    readbackMs: stages.readback.sinceActivationMs,
    readbackFromReceiptMs: stages.readback.sinceReceiptMs,
  }

  const optionPress = pickPracticeActivation(snapshot.activations ?? [], 'option')
  const driverInputMs =
    optionPress && Number.isFinite(inputtableSample?.tMs)
      ? optionPress.atMs - inputtableSample.tMs
      : null
  const driverIdleMs =
    Number.isFinite(activationMs) && Number.isFinite(samples[0]?.tMs)
      ? Math.max(0, activationMs - samples[0].tMs)
      : null

  // Blocking account: the task wait ends at the first frame where the formal
  // question is actually answerable; a preview-only frame is blocked by its own
  // cause. Workbench waits end when the formal pack's own control is usable.
  const accountSamples = samples.map((sample) => ({
    ...sample,
    taskSatisfied: Boolean(
      sample.formallyAnswerable && Number.isFinite(replayStartMs) && sample.tMs >= replayStartMs,
    ),
    learningAction: sample.learningAction,
  }))
  let account = null
  if (
    Number.isFinite(activationMs) &&
    Number.isFinite(untilMs) &&
    untilMs >= activationMs &&
    accountSamples.length > 0
  ) {
    account = buildBlockingAccount({
      samples: accountSamples,
      activationMs,
      untilMs,
      attemptStartsMs: [activationMs],
    })
    account.driverIdleMs = driverIdleMs ?? account.driverIdleMs
    account.driverInputMs = driverInputMs
  }

  const receiptAtMs = receiptSample?.tMs ?? null
  const answerLeaksBeforeReceipt = uniqueOrdered(
    samples
      .filter((sample) => {
        if (sample.tMs < (activationMs ?? -Infinity)) return false
        if (receiptAtMs !== null) return sample.tMs < receiptAtMs
        return true
      })
      .flatMap((sample) => sample.answerLeaks),
  )
  const previewLeaks = uniqueOrdered(
    samples.flatMap((sample) => sample.preview?.leaks ?? []),
  )
  const previewViolations = uniqueOrdered(
    samples
      .filter(
        (sample) =>
          sample.preview?.present &&
          (sample.preview.controlCount > 0 ||
            sample.preview.identityPresent ||
            sample.preview.reason === 'preview-has-controls' ||
            sample.preview.reason === 'preview-has-identity'),
      )
      .map((sample) => sample.preview.reason || 'preview-violation'),
  )
  const beforeSubmitSamples = samples.filter((sample) => {
    if (sample.tMs < (activationMs ?? -Infinity)) return false
    if (Number.isFinite(submitPress?.atMs)) return sample.tMs < submitPress.atMs
    if (receiptAtMs !== null) return sample.tMs < receiptAtMs
    return true
  })
  const selectedKeysBeforeSubmit = uniqueOrdered(
    beforeSubmitSamples.flatMap((sample) => sample.selectedKeys ?? []),
  )
  const hintShownBeforeSubmit = beforeSubmitSamples.some((sample) => sample.hintShown)

  const requests = snapshot.meta?.apiRequests ?? apiRequests ?? []
  const apiWrites = requests.filter((item) => item.method !== 'GET')
  const expectedApiWrites = apiWrites.filter(isAllowedWrite)
  const unexpectedApiWrites = apiWrites.filter((item) => !isAllowedWrite(item))
  const offOriginRequests = snapshot.meta?.externalRequests ?? externalRequests ?? []

  const diagnostics = {
    pageErrors,
    networkErrors,
    httpErrors,
    probeError: snapshot.probeError ?? null,
    cancelled: snapshot.cancelReason ?? null,
    apiRequests: requests,
    apiWrites,
    expectedApiWrites,
    unexpectedApiWrites,
    externalRequests: offOriginRequests,
    readbackVerified,
    answerLeaks: answerLeaksBeforeReceipt,
    previewViolations,
    session,
    journeyError,
  }

  let error = null
  if (pageErrors.length > 0) error = { kind: 'page-error', message: pageErrors[0] }
  else if (journeyError) error = { kind: journeyError.kind ?? 'driver-error', message: journeyError.message ?? null }
  else if (networkErrors.length > 0) error = { kind: 'network-error', message: JSON.stringify(networkErrors[0]) }
  else if (httpErrors.length > 0) error = { kind: 'http-error', message: JSON.stringify(httpErrors[0]) }
  else if (snapshot.probeError) error = { kind: 'probe-error', message: snapshot.probeError }
  else if (offOriginRequests.length > 0) error = { kind: 'external-request', message: JSON.stringify(offOriginRequests[0]) }
  else if (unexpectedApiWrites.length > 0) error = { kind: 'unexpected-app-write', message: JSON.stringify(unexpectedApiWrites) }
  else if (previewViolations.length > 0) error = { kind: 'preview-violation', message: JSON.stringify(previewViolations) }
  else if (answerLeaksBeforeReceipt.length > 0) error = { kind: 'answer-leak', message: JSON.stringify(answerLeaksBeforeReceipt) }
  else if (readbackObserved && readbackVerified !== true) {
    error = { kind: 'readback-mismatch', message: JSON.stringify(readback) }
  }

  const targetSatisfied =
    receiptSample !== null && readbackObserved && readbackVerified === true && error === null
  let outcome
  if (!Number.isFinite(activationMs)) {
    outcome = { kind: 'UNOBSERVED', reason: 'no-trusted-activation', atMs: null }
  } else if (snapshot.cancelReason) {
    outcome = { kind: 'CANCELLED', reason: 'activation-cancelled', atMs: null }
  } else if (error) {
    outcome = { kind: 'FAILED', reason: error.kind, atMs: null, message: error.message }
  } else if (cancelPress && terminalKind === 'cancelled') {
    outcome = { kind: 'CANCELLED', reason: 'user-cancel', atMs: cancelPress.atMs }
  } else if (targetSatisfied) {
    outcome = { kind: 'SATISFIED', reason: 'formal-answer-readback', atMs: readbackAtMs }
  } else if (Number.isFinite(untilMs)) {
    outcome = { kind: 'TIMEOUT', reason: terminal.kind, atMs: untilMs }
  } else {
    outcome = { kind: 'UNOBSERVED', reason: 'target-not-observed', atMs: null }
  }

  const practice = {
    ...previewDetailsResult,
    answerLeaksBeforeReceipt,
    previewLeaks,
    hintShownBeforeSubmit,
    selectedKeysBeforeSubmit,
    submission: readback?.submission ?? null,
    formalIdentity: readback
      ? {
          packId: readback.packId ?? null,
          itemId: readback.itemId ?? null,
          questionId: readback.questionId ?? null,
          submissionsCount: readback.submissionsCount ?? null,
          uniqueFormalRecord: readback.uniqueFormalRecord ?? null,
          identityMatches: readback.identityMatches ?? null,
          assistanceMatches: readback.assistanceMatches ?? null,
          packMatchesExpected: readback.packMatchesExpected ?? null,
          expectedPackId: readback.expectedPackId ?? null,
          selectedKeys: readback.selectedKeys ?? null,
          expectedSelectKeys: readback.expectedSelectKeys ?? null,
          hintUsed: readback.hintUsed ?? null,
        }
      : null,
    readback,
  }

  return {
    pressKind: 'generatePractice',
    issue: 1244,
    activation,
    submitPress,
    cancelPress,
    hintPress,
    marks,
    stages,
    missingStages,
    outcome,
    terminal,
    account,
    capabilities: aggregatePracticeCapabilities(
      Number.isFinite(activationMs)
        ? samples.filter((sample) => sample.tMs >= activationMs)
        : samples,
    ),
    practice,
    diagnostics,
    preExistingPack,
    sampleCount: samples.length,
    deadlineMs: Number.isFinite(untilMs) ? untilMs : null,
  }
}

function median(values) {
  const picked = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b)
  if (picked.length === 0) return null
  return picked[Math.floor(picked.length / 2)]
}

export function summarisePracticeReports(reports = []) {
  const byOutcome = {}
  for (const report of reports) {
    byOutcome[report.outcome.kind] = (byOutcome[report.outcome.kind] ?? 0) + 1
  }
  const markFields = [
    'thinkableMs',
    'inputtableMs',
    'formallyAnswerableMs',
    'submitReceiptMs',
    'submitReceiptFromSubmitMs',
    'readbackMs',
    'readbackFromReceiptMs',
  ]
  const marks = {}
  for (const field of markFields) {
    marks[field] = median(reports.map((report) => report.marks?.[field]))
  }
  const taskTotals = reports
    .map((report) => report.account?.task?.totalMs)
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b)
  const workbenchTotals = reports
    .map((report) => report.account?.workbench?.totalMs)
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b)
  const missingByStage = new Map()
  for (const report of reports) {
    for (const item of report.missingStages ?? []) {
      if (!missingByStage.has(item.stage)) missingByStage.set(item.stage, [])
      const reasons = missingByStage.get(item.stage)
      if (!reasons.includes(item.reason)) reasons.push(item.reason)
    }
  }
  const missingStages = PRACTICE_STAGES.filter((stage) => missingByStage.has(stage)).map(
    (stage) => ({ stage, reasons: missingByStage.get(stage) }),
  )
  const performanceClaim =
    reports.length > 0 &&
    reports.every(
      (report) =>
        report.outcome.kind === 'SATISFIED' &&
        report.diagnostics?.readbackVerified === true &&
        (report.diagnostics?.answerLeaks?.length ?? 0) === 0 &&
        (report.diagnostics?.unexpectedApiWrites?.length ?? 0) === 0,
    )
  return {
    runs: reports.length,
    byOutcome,
    marks,
    missingStages,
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
    performanceClaim,
  }
}
