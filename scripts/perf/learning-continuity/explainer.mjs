// What counts as the explainer journey being on screen, and when (#1243).
//
// The page collects facts per frame in `probe.mjs`; this module judges them on
// the driver's own clock copy, with the same interval-union account and outcome
// vocabulary LC-01 established. Nothing here calls a model or knows a provider:
// the controlled fake model runs in an isolated backend, and every number below
// is reproducible from a saved snapshot with no browser.
//
// The positive evidence is deliberately content-based. A rehearsal is judged on
// the synthetic sentences the run itself asked for, never on a UI label:
//
//   preview       the live preview block is visible and prints the new version's
//                 first sentence; the old version's text never counts as one
//   full body     the published explainer body is visible and prints every new
//                 paragraph the run expects; old text is checked separately
//   interactive   the sandbox frame is visible, has a document, and its own
//                 script has reported height + state; a static answer is
//                 `not_applicable`, never `blocked`
//   readback      after completion a trusted reopen finds the published body again
//
// A late preview — one observed after the learner cancelled or after the new
// body landed — is recorded as a diagnostic and never becomes a mark.

import {
  describeLearningAction,
  isVisiblePlacement,
  normaliseBodyText,
} from './observe.mjs'
import { aggregateCapabilities } from './replay.mjs'
import {
  CLOCKS,
  buildBlockingAccount,
  classifyOutcome,
  isTrustedActivation,
  markDurationMs,
} from './timeline.mjs'

// The four marks the measure is asked to publish, plus the interaction
// applicability that keeps a static answer honest.
export const MARK_FIELDS = [
  'feedbackMs',
  'firstParagraphMs',
  'completeBodyMs',
  'interactionMs',
  'officialReadbackMs',
]

// Scenario ledger: the family decides whether a latency claim is allowed, the
// expected outcome and model-call count make a controlled replay auditable.
export const EXPLAINER_SCENARIOS = {
  'first-generation': {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  regenerate: {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  'cache-hit': {
    family: 'performance',
    activation: 'openExplainer',
    expectedOutcome: 'SATISFIED',
    requiresSession: false,
    sessionState: null,
    expectedCalls: 0,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  'parallel-reading': {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  'parallel-note': {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  retry: {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 2,
    expectedRetries: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  static: {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: false,
  },
  'blank-preview': {
    family: 'performance',
    activation: 'generate',
    expectedOutcome: 'SATISFIED',
    requiresSession: true,
    sessionState: 'completed',
    expectedCalls: 1,
    requiresOldVersion: false,
    interactiveDefault: true,
  },
  failure: {
    family: 'controlled-failure',
    activation: 'generate',
    expectedOutcome: 'FAILED',
    requiresSession: true,
    sessionState: 'failed',
    expectedCalls: 1,
    requiresOldVersion: true,
    interactiveDefault: true,
  },
  cancel: {
    family: 'controlled-cancel',
    activation: 'generate',
    expectedOutcome: 'CANCELLED',
    requiresSession: true,
    sessionState: 'cancelled',
    expectedCalls: 1,
    requiresOldVersion: true,
    interactiveDefault: true,
  },
  'no-model': {
    family: 'unavailable',
    activation: 'none',
    expectedOutcome: 'UNOBSERVED',
    requiresSession: false,
    sessionState: null,
    expectedCalls: 0,
    requiresOldVersion: false,
    interactiveDefault: false,
    requiresBlockedReason: true,
    requiresArtifact: false,
  },
}

const CLAIMABLE_FAMILIES = new Set(['performance'])

function normaliseList(value) {
  const list = Array.isArray(value) ? value : value ? [value] : []
  return list.map(normaliseBodyText).filter(Boolean)
}

function textContainsAll(text, expected) {
  const wanted = normaliseList(expected)
  if (wanted.length === 0) return { ok: false, missing: [] }
  const body = normaliseBodyText(text)
  const missing = wanted.filter((item) => !body.includes(item))
  return { ok: missing.length === 0, missing }
}

export function describeExplainerPreview(preview, expectedPreview = []) {
  if (!preview || preview.present !== true) {
    return { present: false, valid: false, reason: 'preview-absent', applicable: true }
  }
  const placement = isVisiblePlacement(preview)
  if (!placement.visible) {
    return { present: true, valid: false, reason: placement.reason, applicable: true }
  }
  const match = textContainsAll(preview.text, expectedPreview)
  if (!match.ok) {
    return { present: true, valid: false, reason: 'expected-preview-absent', applicable: true }
  }
  return { present: true, valid: true, reason: 'valid', applicable: true }
}

export function describePublishedBody(body, expectedFull = []) {
  if (!body || body.present !== true) {
    return { present: false, valid: false, reason: 'body-absent' }
  }
  const placement = isVisiblePlacement(body)
  if (!placement.visible) {
    return { present: true, valid: false, reason: placement.reason }
  }
  const match = textContainsAll(body.text, expectedFull)
  if (!match.ok) {
    return {
      present: true,
      valid: false,
      reason: 'expected-body-absent',
      missing: match.missing,
    }
  }
  return { present: true, valid: true, reason: 'valid' }
}

export function describeOldBody(body, expectedOld = []) {
  const wanted = normaliseList(expectedOld)
  if (wanted.length === 0) return { applicable: false, valid: false, reason: 'no-old-version' }
  if (!body || body.present !== true) {
    return { applicable: true, valid: false, reason: 'old-body-absent' }
  }
  const placement = isVisiblePlacement(body)
  if (!placement.visible) {
    return { applicable: true, valid: false, reason: placement.reason }
  }
  const match = textContainsAll(body.text, wanted)
  if (!match.ok) {
    return { applicable: true, valid: false, reason: 'expected-old-body-absent' }
  }
  return { applicable: true, valid: true, reason: 'old-version-readable' }
}

export function describeInteraction(interactive, expectedInteractive) {
  if (!expectedInteractive) {
    return { applicable: false, ready: false, reason: 'not-applicable' }
  }
  if (!interactive || interactive.present !== true) {
    return { applicable: true, ready: false, reason: 'frame-absent' }
  }
  const placement = isVisiblePlacement(interactive)
  if (!placement.visible) {
    return { applicable: true, ready: false, reason: placement.reason }
  }
  if (interactive.documentPresent !== true) {
    return { applicable: true, ready: false, reason: 'frame-empty' }
  }
  const heightSeen = Number.isFinite(interactive.heightMessageAtMs)
  const stateSeen =
    Number.isFinite(interactive.stateMessageAtMs) ||
    (typeof interactive.stepReadout === 'string' && interactive.stepReadout.trim().length > 0)
  if (!heightSeen) {
    return { applicable: true, ready: false, reason: 'frame-height-unreported' }
  }
  if (!stateSeen) {
    return { applicable: true, ready: false, reason: 'frame-state-unreported' }
  }
  return { applicable: true, ready: true, reason: 'operable' }
}

function pickTrusted(activations, predicate) {
  return activations.find((event) => isTrustedActivation(event) && predicate(event)) ?? null
}

export function pickExplainerActivation(activations = [], kind) {
  const match = pickTrusted(activations, (event) => {
    if (kind === 'generate') return event.onGenerateControl === true
    if (kind === 'cancel') return event.onCancelGenerate === true
    if (kind === 'openExplainer') return event.onReopenExplainer === true
    return false
  })
  if (!match) return null
  return {
    atMs: match.atMs,
    clock: CLOCKS.page.id,
    type: match.type,
    key: match.key ?? null,
    generateAction: match.generateAction ?? null,
    viewTab: match.viewTab ?? null,
  }
}

export function framesToExplainerSamples(
  frames = [],
  { expected = {}, expectedInteractive = false } = {},
) {
  const previewExpected = expected.preview ?? []
  const fullExpected = expected.full ?? []
  const oldExpected = expected.old ?? []
  const samples = []
  let carried = null
  for (const frame of frames) {
    if (frame.facts) carried = frame.facts
    if (!carried) continue
    const generation = carried.generation ?? {}
    const reading = describeReadingForExplainer(carried, expected)
    const preview = describeExplainerPreview(generation.preview, previewExpected)
    const body = describePublishedBody(generation.body, fullExpected)
    const oldBody = describeOldBody(generation.body, oldExpected)
    const interactive = describeInteraction(generation.interactive, expectedInteractive)
    const baseAction = describeLearningAction({
      reading,
      explainer: carried.explainer,
      practice: carried.practice,
      studyAction: carried.studyAction,
    })
    const note = carried.noteEditing ?? { state: 'unobserved', reason: null }
    const noteAvailable = note.state === 'available'
    const nonBaseUnknown = note.state === 'unknown'
    let workbenchState = baseAction.state
    if (noteAvailable) workbenchState = 'available'
    else if (workbenchState !== 'available' && nonBaseUnknown) workbenchState = 'unknown'
    const failure = generation.failure ?? { present: false }
    const blocked = generation.blocked ?? { present: false }
    let cause = null
    if (!body.valid) {
      if (failure.present) cause = `explainer-failure:${failure.kind || 'unknown'}`
      else if (blocked.present) cause = `explainer-model-blocked:${blocked.reason || 'unknown'}`
      else if (generation.generating) {
        cause = preview.valid ? 'explainer-preview-only' : 'explainer-generating-no-preview'
      } else if (oldBody.valid) cause = 'explainer-old-version-only'
      else if (body.present) cause = `explainer-body-${body.reason || 'unreadable'}`
      else cause = 'explainer-body-absent'
    }
    samples.push({
      tMs: frame.tMs,
      taskSatisfied: body.valid,
      cause,
      learningAction: workbenchState,
      reading,
      action: baseAction,
      noteEditing: note,
      generation,
      preview,
      body,
      oldBody,
      interactive,
      chrome: carried.chrome,
      scope: carried.scope,
    })
  }
  return samples
}

function describeReadingForExplainer(carried, expected) {
  if (!carried.reading || !carried.reading.panelPresent) return null
  const wanted = normaliseList(expected.reading ?? [])
  const text = (carried.reading.candidates ?? [])
    .map((candidate) => candidate.text ?? '')
    .join('\n')
  const matched = wanted.some((item) => normaliseBodyText(text).includes(item))
  if (!matched) {
    return { readable: false, reason: 'expected-text-absent' }
  }
  const visible = (carried.reading.candidates ?? []).some(
    (candidate) =>
      isVisiblePlacement(candidate).visible &&
      wanted.some((item) => normaliseBodyText(candidate.text ?? '').includes(item)),
  )
  return { readable: visible, reason: visible ? 'readable' : 'not-fully-in-viewport' }
}

function since(activationMs, atMs) {
  if (!Number.isFinite(activationMs) || !Number.isFinite(atMs)) return null
  return markDurationMs(
    { atMs: activationMs, clock: CLOCKS.page.id },
    { atMs, clock: CLOCKS.page.id },
  ).valueMs
}

function firstSample(samples, afterMs, predicate) {
  for (const sample of samples) {
    if (sample.tMs < afterMs) continue
    if (predicate(sample)) return sample
  }
  return null
}

function verifyOutcome(verification, scenario, expected, checks, expectedSource) {
  const spec = EXPLAINER_SCENARIOS[scenario] ?? EXPLAINER_SCENARIOS['first-generation']
  const session = verification.session ?? null
  const artifact = verification.artifact ?? null
  const readback = verification.readback ?? null
  const source = verification.source ?? null
  const model = verification.model ?? {}

  if (source) {
    const ref = source.threadSourceRef ?? null
    const unitMatches =
      !expectedSource ||
      (Boolean(ref) &&
        ref.learningUnitId === expectedSource.learningUnitId &&
        ref.documentId === expectedSource.documentId)
    checks.sourceVerified = source.unitBound === true && unitMatches
  } else {
    checks.sourceVerified = false
  }

  if (!spec.requiresSession) {
    checks.sessionVerified = session === null || session === undefined || session.state === undefined
  } else {
    checks.sessionVerified =
      Boolean(session) &&
      typeof session.sessionId === 'string' &&
      session.sessionId.length > 0 &&
      session.state === spec.sessionState
  }

  const artifactId = typeof artifact?.artifactId === 'string' ? artifact.artifactId : null
  const revision = Number.isInteger(artifact?.revision) ? artifact.revision : null
  const requiresArtifact = spec.requiresArtifact !== false
  if (!requiresArtifact) {
    checks.versionVerified = artifact === null
    checks.complexityExpected = artifact === null
    checks.readbackVerified = readback === null
  } else {
    let versionOk = Boolean(artifactId) && revision !== null && revision >= 1
    if (versionOk && spec.requiresOldVersion) {
      versionOk =
        !spec.requiresSession ||
        (session?.artifactId === null &&
          session?.artifactRevision === null &&
          session?.state === spec.sessionState)
      const before = verification.version?.beforeRevision
      if (Number.isInteger(before)) versionOk = version === before
    } else if (versionOk && spec.requiresSession) {
      versionOk =
        session?.artifactId === artifactId &&
        Number(session?.artifactRevision) === revision
    }
    if (versionOk && verification.version?.beforeRevision != null && spec.expectedOutcome === 'SATISFIED') {
      const before = Number(verification.version.beforeRevision)
      if (Number.isInteger(before) && scenario === 'regenerate') versionOk = revision > before
    }
    checks.versionVerified = versionOk
    checks.complexityExpected =
      Boolean(artifact) &&
      artifact.complexity === (spec.interactiveDefault ? 'interactive' : 'static_card')

    const wantedReadback = spec.requiresOldVersion ? expected.old : expected.full
    const readbackText = readback?.bodyText ?? readback?.summaryMarkdown ?? null
    const readbackMatch = textContainsAll(readbackText ?? '', wantedReadback)
    checks.readbackVerified =
      Boolean(readback) &&
      readback.httpStatus === 200 &&
      readback.artifactId === artifactId &&
      Number(readback.revision) === revision &&
      (readback.envelopeStatus === undefined || readback.envelopeStatus === 'cache_hit') &&
      readbackMatch.ok
  }

  const calls = Number.isInteger(model.calls) ? model.calls : null
  const retries = Number.isInteger(model.retries)
    ? model.retries
    : calls !== null
      ? Math.max(0, calls - 1)
      : null
  let callsOk = calls !== null && retries !== null
  if (spec.expectedCalls === 0) callsOk = calls === 0 && retries === 0
  if (spec.expectedCalls === 1) callsOk = calls === 1 && retries === 0
  if (spec.expectedCalls === 2) callsOk = calls === 2 && retries === 1
  checks.modelCallsExpected = callsOk
  checks.tokensStated =
    Boolean(model.tokenAvailability) &&
    typeof model.tokenAvailability.available === 'boolean' &&
    (model.tokenAvailability.available === true ||
      typeof model.tokenAvailability.reason === 'string')
}

function parallelSummary(samples, activationMs, untilMs) {
  const stats = {
    reading: { observed: false, frames: 0, ms: 0 },
    noteEditing: { observed: false, frames: 0, ms: 0 },
  }
  if (!Number.isFinite(activationMs) || !Number.isFinite(untilMs)) return stats
  for (let index = 0; index < samples.length; index += 1) {
    const sample = samples[index]
    if (sample.tMs < activationMs || sample.tMs > untilMs) continue
    if (sample.taskSatisfied === true) continue
    const next = samples[index + 1]?.tMs
    const endMs = Math.min(Number.isFinite(next) ? next : untilMs, untilMs)
    const duration = Math.max(0, endMs - sample.tMs)
    if (sample.action?.actions?.reading?.state === 'available') {
      stats.reading.observed = true
      stats.reading.frames += 1
      stats.reading.ms += duration
    }
    if (sample.noteEditing?.state === 'available') {
      stats.noteEditing.observed = true
      stats.noteEditing.frames += 1
      stats.noteEditing.ms += duration
    }
  }
  return stats
}

export function buildExplainerReport({
  snapshot,
  scenario = 'first-generation',
  expected = {},
  expectedInteractive,
  deadlineMs = null,
  pageErrors = [],
  networkErrors = [],
  httpErrors = [],
  verification = {},
  expectedSource = null,
}) {
  const spec = EXPLAINER_SCENARIOS[scenario] ?? EXPLAINER_SCENARIOS['first-generation']
  const interactiveExpected =
    typeof expectedInteractive === 'boolean' ? expectedInteractive : spec.interactiveDefault
  const expectedWithSource = {
    preview: expected.preview ?? [],
    full: expected.full ?? [],
    old: expected.old ?? [],
    reading: expected.reading ?? [],
  }
  const samples = framesToExplainerSamples(snapshot?.frames ?? [], {
    expected: expectedWithSource,
    expectedInteractive: interactiveExpected,
  })
  const activationKind = spec.activation
  const press =
    activationKind === 'none'
      ? null
      : pickExplainerActivation(snapshot?.activations ?? [], activationKind)
  const cancelPress = pickExplainerActivation(snapshot?.activations ?? [], 'cancel')
  const activationMs = press ? press.atMs : null
  const startedAt = samples[0]?.tMs ?? snapshot?.installedAt ?? null
  const untilMs = Number.isFinite(deadlineMs)
    ? deadlineMs
    : (samples[samples.length - 1]?.tMs ?? startedAt)

  const completeSample = Number.isFinite(activationMs)
    ? samples.find((sample) => sample.tMs >= activationMs && sample.body.valid === true)
    : null
  const completeAt = completeSample ? completeSample.tMs : null
  const cancelMs = cancelPress ? cancelPress.atMs : null
  const cancelled =
    Boolean(snapshot?.cancelReason) ||
    Boolean(cancelMs !== null && (completeAt === null || cancelMs < completeAt))
  const failureSample = Number.isFinite(activationMs)
    ? samples.find((sample) => sample.tMs >= activationMs && sample.generation?.failure?.present)
    : null
  const failureAt = failureSample ? failureSample.tMs : null

  const previewSample = Number.isFinite(activationMs)
    ? firstSample(
        samples,
        activationMs,
        (sample) =>
          sample.preview.valid === true &&
          (cancelMs === null || sample.tMs <= cancelMs) &&
          (completeAt === null || sample.tMs <= completeAt),
      )
    : null
  const latePreviews =
    Number.isFinite(activationMs) &&
    samples
      .filter(
        (sample) =>
          sample.tMs >= activationMs &&
          sample.preview.valid === true &&
          ((cancelMs !== null && sample.tMs > cancelMs) ||
            (completeAt !== null && sample.tMs > completeAt)),
      )
      .map((sample) => ({
        tMs: sample.tMs,
        phase:
          cancelMs !== null && sample.tMs > cancelMs ? 'after-cancel' : 'after-complete',
      }))

  const feedbackSample = Number.isFinite(activationMs)
    ? firstSample(samples, activationMs, (sample) => {
        if (activationKind === 'openExplainer') {
          return (
            sample.generation?.body?.present === true ||
            sample.generation?.preview?.present === true ||
            sample.generation?.generating === true ||
            sample.generation?.blocked?.present === true ||
            sample.generation?.failure?.present === true
          )
        }
        return (
          sample.generation?.generating === true ||
          sample.generation?.busyButton === true ||
          sample.generation?.failure?.present === true ||
          sample.generation?.blocked?.present === true
        )
      })
    : null
  const interactionSample =
    interactiveExpected && Number.isFinite(activationMs)
      ? firstSample(
          samples,
          completeAt ?? activationMs,
          (sample) => sample.body.valid === true && sample.interactive.ready === true,
        )
      : null

  const reopenPress =
    activationKind === 'openExplainer'
      ? null
      : pickTrusted(
          (snapshot?.activations ?? []).filter(
            (event) =>
              isTrustedActivation(event) &&
              (reopenFilterAfter(event, completeAt ?? activationMs, cancelMs)),
          ),
          (event) => event.onReopenExplainer === true,
        )
  const reopenActivation = reopenPress
    ? {
        atMs: reopenPress.atMs,
        clock: CLOCKS.page.id,
        type: reopenPress.type,
        key: reopenPress.key ?? null,
      }
    : null
  const reopenSample = reopenActivation
    ? firstSample(
        samples,
        reopenActivation.atMs,
        (sample) => sample.body.valid === true,
      )
    : null

  const officialReadbackAt =
    activationKind === 'openExplainer'
      ? completeAt
      : reopenSample
        ? reopenSample.tMs
        : completeAt
  const officialReadbackMs = since(activationMs, officialReadbackAt)

  let outcome
  if (activationKind === 'none') {
    const blocked = firstSample(samples, startedAt ?? 0, (sample) =>
      Boolean(sample.generation?.blocked?.present),
    )
    const reason = blocked?.generation?.blocked?.reason
      ? `model-blocked:${blocked.generation.blocked.reason}`
      : 'model-blocked:no_profile'
    outcome = {
      kind: 'UNOBSERVED',
      reason,
      atMs: null,
      modelReason: blocked?.generation?.blocked?.reason ?? null,
    }
  } else {
    const error = explainerError({ pageErrors, networkErrors, httpErrors, snapshot })
    const scenarioError =
      error ??
      (failureSample && !completeSample
        ? {
            kind: 'explainer-failure',
            message:
              failureSample.generation?.failure?.text ||
              failureSample.generation?.failure?.reason ||
              'explainer generation failed',
          }
        : null)
    outcome = classifyOutcome({
      activationMs,
      cancelled,
      error: scenarioError,
      targetSatisfiedAtMs: completeAt,
      deadlineAtMs: Number.isFinite(untilMs) ? untilMs : null,
    })
  }

  const accountUntilMs =
    cancelled && cancelMs !== null ? Math.min(cancelMs, Number.isFinite(untilMs) ? untilMs : cancelMs) : untilMs
  const account =
    Number.isFinite(activationMs) && Number.isFinite(accountUntilMs)
      ? buildBlockingAccount({
          samples,
          activationMs,
          untilMs: accountUntilMs,
          attemptStartsMs: [activationMs],
        })
      : null

  const parallel = parallelSummary(samples, activationMs, Number.isFinite(untilMs) ? untilMs : 0)

  const marks = {
    generate:
      press && activationKind === 'generate'
        ? {
            activation: {
              atMs: press.atMs,
              clock: press.clock,
              type: press.type,
              key: press.key,
              generateAction: press.generateAction,
            },
            feedbackMs: since(activationMs, feedbackSample?.tMs ?? null),
            firstParagraphMs: since(activationMs, previewSample?.tMs ?? null),
            completeBodyMs: since(activationMs, completeAt),
            interactionMs: since(activationMs, interactionSample?.tMs ?? null),
            interactionApplicability: interactiveExpected ? 'applicable' : 'not_applicable',
            officialReadbackMs,
          }
        : null,
    openExplainer:
      press && activationKind === 'openExplainer'
        ? {
            activation: {
              atMs: press.atMs,
              clock: press.clock,
              type: press.type,
              key: press.key,
              viewTab: press.viewTab,
            },
            feedbackMs: since(activationMs, feedbackSample?.tMs ?? null),
            completeBodyMs: since(activationMs, completeAt),
            interactionMs: since(activationMs, interactionSample?.tMs ?? null),
            interactionApplicability: interactiveExpected ? 'applicable' : 'not_applicable',
            officialReadbackMs,
          }
        : null,
    reopen: reopenActivation
      ? {
          activation: reopenActivation,
          bodyReadableMs: since(reopenActivation.atMs, reopenSample?.tMs ?? null),
        }
      : null,
    cancel: cancelPress
      ? {
          activation: {
            atMs: cancelPress.atMs,
            clock: cancelPress.clock,
            type: cancelPress.type,
            key: cancelPress.key,
          },
        }
      : null,
  }

  const final = samples[samples.length - 1] ?? null
  const terminalAt = cancelMs ?? failureAt ?? activationMs
  const oldVersionSamples = Number.isFinite(terminalAt)
    ? samples.filter((sample) => sample.tMs >= terminalAt && sample.oldBody?.valid === true)
    : []
  const oldVersionKept = spec.requiresOldVersion
    ? oldVersionSamples.length > 0 &&
      samples[samples.length - 1]?.oldBody?.valid === true &&
      previewSample === null &&
      completeAt === null
    : null

  const checks = {
    activationObserved: activationKind === 'none' ? samples.length > 0 : Boolean(press),
    outcomeExpected: outcome.kind === spec.expectedOutcome,
    latePreviewNotCounted:
      previewSample === null ||
      latePreviews.every((item) => item.tMs !== previewSample.tMs),
    interactionApplicable: (() => {
      const container = marks.generate ?? marks.openExplainer ?? null
      if (container === null) return true
      return container.interactionApplicability ===
        (interactiveExpected ? 'applicable' : 'not_applicable')
    })(),
  }
  if (spec.requiresOldVersion) checks.oldVersionKept = oldVersionKept === true
  if (spec.expectedOutcome === 'SATISFIED' && interactiveExpected) {
    checks.interactionOperable = interactionSample !== null
  }
  if (spec.requiresBlockedReason) {
    checks.modelReasonStated =
      outcome.kind === 'UNOBSERVED' &&
      typeof outcome.reason === 'string' &&
      outcome.reason.startsWith('model-blocked:') &&
      outcome.reason.length > 'model-blocked:'.length
  }
  verifyOutcome(verification, scenario, expectedWithSource, checks, expectedSource)

  const activationToSatisfied = completeSample
    ? markDurationMs(
        { atMs: activationMs, clock: CLOCKS.page.id },
        { atMs: completeSample.tMs, clock: CLOCKS.page.id },
      )
    : {
        valueMs: null,
        clock: CLOCKS.page.id,
        mixedClock: false,
        reason: outcome.reason,
      }

  return {
    journey: 'explainer',
    scenario,
    scenarioFamily: spec.family,
    pressKind: activationKind,
    press,
    cancelPress,
    reopenPress: reopenActivation,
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
    parallel,
    final: final
      ? {
          body: final.body,
          preview: final.preview,
          interactive: final.interactive,
          oldBody: final.oldBody,
          action: final.action,
          noteEditing: final.noteEditing,
          chrome: final.chrome,
          scope: final.scope,
        }
      : null,
    capabilities: aggregateCapabilities(samples),
    diagnostics: {
      pageErrors,
      networkErrors,
      httpErrors,
      probeError: snapshot?.probeError ?? null,
      cancelled: snapshot?.cancelReason ?? null,
      latePreviews,
      latePreviewCount: latePreviews.length,
      failureAt,
      cancelAt: cancelMs,
      completeAt,
      previewAt: previewSample?.tMs ?? null,
      oldVersionKept,
    },
    verification,
    checks,
    expected: {
      preview: normaliseList(expectedWithSource.preview),
      full: normaliseList(expectedWithSource.full),
      old: normaliseList(expectedWithSource.old),
      reading: normaliseList(expectedWithSource.reading),
    },
    expectedInteractive: interactiveExpected,
    interactionApplicability: interactiveExpected ? 'applicable' : 'not_applicable',
    satisfiedSpans: bodySpans(samples),
    sampleCount: samples.length,
  }
}

function reopenFilterAfter(event, completeAt, cancelMs) {
  if (cancelMs !== null) return event.atMs > cancelMs
  if (completeAt !== null) return event.atMs > completeAt
  return true
}

function explainerError({ pageErrors, networkErrors, httpErrors, snapshot }) {
  if (pageErrors.length > 0) return { kind: 'page-error', message: pageErrors[0] }
  if (networkErrors.length > 0) {
    return { kind: 'network-error', message: JSON.stringify(networkErrors[0]) }
  }
  if (httpErrors.length > 0) {
    return { kind: 'http-error', message: JSON.stringify(httpErrors[0]) }
  }
  if (snapshot?.probeError) return { kind: 'probe-error', message: snapshot.probeError }
  return null
}

function bodySpans(samples) {
  const spans = []
  let open = null
  for (const sample of samples) {
    const met = sample.body.valid === true
    if (met && open === null) open = sample.tMs
    if (!met && open !== null) {
      spans.push({ startMs: open, endMs: sample.tMs })
      open = null
    }
  }
  if (open !== null) spans.push({ startMs: open, endMs: null })
  return spans
}

export function summariseExplainerReports(reports) {
  const byOutcome = {}
  for (const report of reports) {
    byOutcome[report.outcome.kind] = (byOutcome[report.outcome.kind] ?? 0) + 1
  }
  const values = reports
    .map((report) => report.activationToSatisfiedMs)
    .filter((value) => Number.isFinite(value))
    .sort((a, b) => a - b)
  const median = (values) => {
    const picked = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b)
    if (picked.length === 0) return null
    return picked[Math.floor(picked.length / 2)]
  }
  const markField = (field) =>
    median(
      reports
        .map((report) => {
          const container = report.marks?.generate ?? report.marks?.openExplainer ?? null
          return container ? container[field] : null
        })
        .filter((value) => value !== undefined),
    )
  const marks = {}
  for (const field of MARK_FIELDS) marks[field] = markField(field)
  const taskTotals = reports
    .map((report) => report.account?.task?.totalMs)
    .filter((value) => Number.isFinite(value))
  const workbenchTotals = reports
    .map((report) => report.account?.workbench?.totalMs)
    .filter((value) => Number.isFinite(value))

  const allChecksPassed = reports.every(
    (report) =>
      report.checks &&
      Object.values(report.checks).every((value) => value === true),
  )
  const expectedOutcomesMet = reports.every((report) => {
    const spec = EXPLAINER_SCENARIOS[report.scenario]
    return Boolean(spec) && report.outcome.kind === spec.expectedOutcome
  })
  const performanceClaim =
    reports.length > 0 &&
    reports.every(
      (report) =>
        CLAIMABLE_FAMILIES.has(report.scenarioFamily) &&
        report.outcome.kind === 'SATISFIED' &&
        Number.isFinite(report.activationToSatisfiedMs) &&
        report.checks &&
        Object.values(report.checks).every((value) => value === true),
    )

  return {
    runs: reports.length,
    scenarios: [...new Set(reports.map((report) => report.scenario))],
    byOutcome,
    expectedOutcomesMet,
    allChecksPassed,
    marks,
    satisfiedRuns: values.length,
    activationToSatisfiedMs: {
      min: values[0] ?? null,
      median: values.length ? values[Math.floor(values.length / 2)] : null,
      max: values[values.length - 1] ?? null,
      nearestRankP95:
        values.length === 0
          ? null
          : values[Math.min(values.length - 1, Math.ceil(0.95 * values.length) - 1)],
      all: values,
    },
    taskBlockedMs: {
      min: taskTotals.length ? Math.min(...taskTotals) : null,
      max: taskTotals.length ? Math.max(...taskTotals) : null,
      all: taskTotals,
    },
    workbenchBlockedMs: {
      min: workbenchTotals.length ? Math.min(...workbenchTotals) : null,
      max: workbenchTotals.length ? Math.max(...workbenchTotals) : null,
      all: workbenchTotals,
    },
    undecidedCapabilities: [
      ...new Set(reports.flatMap((report) => report.capabilities?.undecided ?? [])),
    ].sort(),
    performanceClaim,
    gatePassed: reports.length > 0 && expectedOutcomesMet && allChecksPassed,
  }
}
