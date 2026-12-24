// Observation adapter and judge for workbench state switching and restore (#1245).
//
// The page probe (`state-probe.mjs`) collects facts per animation frame; this
// module turns those facts into comparable state, judges what a return or a late
// background read did to it, and aggregates a series with explicit denominators.
// Nothing here touches a browser, so the same judgements are reproducible from
// saved snapshots and pinned by `restore.test.mjs`.
//
// Three event sources stay apart on purpose:
//   active-navigation   a trusted press on a view tab, a thread link or a toggle
//   active-input        trusted typing or clicking into the note textarea
//   background-late     a controlled delayed background read arriving later
//   content-revision    a server-side revision change made while away
// A change with none of them behind it is `unexplained` instead of being folded
// into one of the two expected causes.

export const RESTORE_DIMENSIONS = [
  'view',
  'sourceAnchor',
  'noteDraft',
  'focus',
  'selection',
  'practice',
]

export const DEFAULT_SCROLL_TOLERANCE_PX = 4
export const DEFAULT_LAYOUT_TOLERANCE_PX = 8

const MODEL_CALL_PATTERNS = [
  /^\/api\/study-threads\/[^/]+\/practice-pack$/,
  /^\/api\/study-threads\/[^/]+\/practice-pack\/items\/[^/]+\/retest-variant$/,
  /^\/api\/artifacts\/explainers$/,
  /^\/api\/agent\/runs$/,
  /^\/api\/learning-units\/[^/]+\/generate-questions$/,
  /^\/api\/documents\/[^/]+\/generate-learning-units$/,
]

function finiteOrNull(value) {
  return typeof value === 'number' && Number.isFinite(value) ? value : null
}

function noteBodyOf(note = {}) {
  const raw = typeof note.value === 'string' ? note.value : typeof note.body === 'string' ? note.body : ''
  if (raw !== '' || note.dirty) return raw
  const drafts = Array.isArray(note.persistedDrafts) ? note.persistedDrafts : []
  for (const entry of drafts) {
    if (typeof entry?.body === 'string' && entry.body !== '') return entry.body
  }
  return raw
}

function noteRevisionOf(note = {}) {
  if (Number.isFinite(note.revision)) return note.revision
  const drafts = Array.isArray(note.persistedDrafts) ? note.persistedDrafts : []
  const first = drafts.find((entry) => Number.isFinite(entry?.baseRevision))
  return first ? first.baseRevision : null
}

// One raw frame's facts into the normalised state every judge compares.
export function extractState(facts = {}) {
  const scope = facts.scope ?? {}
  const view = facts.view ?? {}
  const source = facts.source ?? {}
  const explainer = facts.explainer ?? {}
  const practice = facts.practice ?? {}
  const note = facts.note ?? {}
  const focus = facts.focus?.active ?? null
  const selection = facts.selection ?? null
  const topBlock = source.topBlock ?? null

  return {
    route: scope.route ?? null,
    threadId: scope.threadId ?? null,
    threadRevision: finiteOrNull(scope.threadRevision),
    view: view.active ?? null,
    sourceAnchor: {
      panelOpen: Boolean(source.panelOpen),
      statusAttr: source.statusAttr ?? null,
      blockCount: finiteOrNull(source.blockCount) ?? 0,
      scrollTop: finiteOrNull(source.scrollTop),
      blockId: topBlock?.blockId ?? null,
      textPrefix: topBlock?.textPrefix ?? null,
      stepCurrent: finiteOrNull(source.step?.current),
      stepTotal: finiteOrNull(source.step?.total),
      skeletonPresent: Boolean(source.skeletonPresent),
    },
    explainer: {
      state: explainer.state ?? 'unobserved',
      reason: explainer.reason ?? null,
      readingPresent: Boolean(explainer.readingPresent),
      stepPrefix: explainer.stepPrefix ?? null,
    },
    noteDraft: {
      textareaPresent: Boolean(note.textareaPresent),
      body: typeof note.value === 'string' ? note.value : '',
      effectiveBody: noteBodyOf(note),
      revision: noteRevisionOf(note),
      saveStatusText: note.saveStatusText ?? null,
      dirty: Boolean(note.dirty),
      conflict: Boolean(note.conflict),
      storedView: note.storedView ?? null,
      persistedDrafts: (Array.isArray(note.persistedDrafts) ? note.persistedDrafts : []).map(
        (entry) => ({
          noteId: entry?.noteId ?? null,
          body: typeof entry?.body === 'string' ? entry.body : '',
          baseRevision: finiteOrNull(entry?.baseRevision),
        }),
      ),
    },
    focus: focus
      ? {
          tag: focus.tag ?? null,
          id: focus.id ?? null,
          testId: focus.testId ?? null,
          ariaLabel: focus.ariaLabel ?? null,
          role: focus.role ?? null,
          insideWorkbench: Boolean(focus.insideWorkbench),
        }
      : null,
    selection: selection
      ? {
          source: selection.source ?? 'none',
          start: finiteOrNull(selection.start),
          end: finiteOrNull(selection.end),
          direction: selection.direction ?? null,
          collapsed: selection.collapsed ?? null,
          textPrefix: selection.textPrefix ?? null,
        }
      : null,
    practice: {
      applicable: Boolean(practice.applicable),
      packPresent: Boolean(practice.packPresent),
      questionNumber: finiteOrNull(practice.questionNumber),
      itemCount: finiteOrNull(practice.itemCount) ?? 0,
      options: (Array.isArray(practice.options) ? practice.options : []).map((option) => ({
        key: option?.key ?? null,
        label: option?.label ?? null,
        picked: Boolean(option?.picked),
      })),
      hintVisible: Boolean(practice.hintVisible),
      hintDraftExposed:
        practice.hintDraftExposed === null || practice.hintDraftExposed === undefined
          ? null
          : Boolean(practice.hintDraftExposed),
      blockedReason: practice.blockedReason ?? null,
    },
    layout: facts.layout ?? null,
  }
}

// Carries the last full facts forward across deduplicated frames.
export function framesToStateSamples(frames = []) {
  const samples = []
  let carried = null
  for (const frame of frames) {
    if (frame.facts) carried = frame.facts
    if (!carried) continue
    samples.push({ tMs: frame.tMs, state: extractState(carried), facts: carried })
  }
  return samples
}

function sameJson(a, b) {
  return JSON.stringify(a) === JSON.stringify(b)
}

function unobservable(dimension, reason, before, after, extra = {}) {
  return {
    dimension,
    observable: false,
    restored: null,
    kind: 'unobservable',
    reason,
    before,
    after,
    ...extra,
  }
}

function restoreResult(dimension, observable, restored, kind, reason, before, after, extra = {}) {
  return {
    dimension,
    observable,
    restored,
    kind,
    reason,
    before,
    after,
    ...extra,
  }
}

function describeSourceAnchor(before, after, options) {
  const anchorBefore = before.sourceAnchor
  const anchorAfter = after.sourceAnchor
  const summary = (anchor) => ({
    panelOpen: anchor.panelOpen,
    blockId: anchor.blockId,
    textPrefix: anchor.textPrefix,
    stepCurrent: anchor.stepCurrent,
    stepTotal: anchor.stepTotal,
    scrollTop: anchor.scrollTop,
  })
  const beforeOut = summary(anchorBefore)
  const afterOut = summary(anchorAfter)
  if (!anchorBefore.panelOpen) {
    return unobservable('sourceAnchor', 'panel-was-closed', beforeOut, afterOut)
  }
  if (!anchorAfter.panelOpen) {
    return restoreResult(
      'sourceAnchor',
      true,
      false,
      'changed',
      'panel-closed',
      beforeOut,
      afterOut,
      { delta: { scrollTop: null } },
    )
  }
  const anchorMoved =
    anchorBefore.blockId !== anchorAfter.blockId &&
    (anchorBefore.blockId !== null || anchorAfter.blockId !== null)
      ? true
      : anchorBefore.textPrefix !== anchorAfter.textPrefix
  const scrollDelta =
    anchorBefore.scrollTop !== null && anchorAfter.scrollTop !== null
      ? anchorAfter.scrollTop - anchorBefore.scrollTop
      : null
  const tolerance = options.scrollTolerancePx ?? DEFAULT_SCROLL_TOLERANCE_PX
  const scrollMoved = scrollDelta !== null && Math.abs(scrollDelta) > tolerance
  if (anchorMoved) {
    return restoreResult(
      'sourceAnchor',
      true,
      false,
      'changed',
      'anchor-moved',
      beforeOut,
      afterOut,
      { delta: { scrollTop: scrollDelta } },
    )
  }
  const stepDelta =
    anchorBefore.stepCurrent !== null && anchorAfter.stepCurrent !== null
      ? anchorAfter.stepCurrent - anchorBefore.stepCurrent
      : null
  if (stepDelta !== null && stepDelta !== 0) {
    return restoreResult(
      'sourceAnchor',
      true,
      false,
      'changed',
      'step-moved',
      beforeOut,
      afterOut,
      { delta: { scrollTop: scrollDelta, stepCurrent: stepDelta } },
    )
  }
  if (scrollMoved) {
    return restoreResult(
      'sourceAnchor',
      true,
      false,
      'changed',
      'scroll-moved',
      beforeOut,
      afterOut,
      { delta: { scrollTop: scrollDelta } },
    )
  }
  return restoreResult(
    'sourceAnchor',
    true,
    true,
    'restored',
    'anchor-matches',
    beforeOut,
    afterOut,
    { delta: { scrollTop: scrollDelta } },
  )
}

function describeNoteDraft(before, after, options) {
  const draftBefore = before.noteDraft
  const draftAfter = after.noteDraft
  const bodyBefore = draftBefore.effectiveBody
  const bodyAfter = draftAfter.effectiveBody
  const revisionBefore = draftBefore.revision
  const revisionAfter = draftAfter.revision
  const revisionChanged =
    revisionBefore !== null && revisionAfter !== null && revisionBefore !== revisionAfter
  const revision = { before: revisionBefore, after: revisionAfter }
  const extra = { revision, revisionChanged, overwritten: false }

  if (bodyBefore === bodyAfter) {
    return restoreResult(
      'noteDraft',
      true,
      true,
      'restored',
      revisionChanged ? 'body-matches-revision-moved' : 'draft-matches',
      bodyBefore,
      bodyAfter,
      extra,
    )
  }
  if (bodyBefore !== '' && bodyAfter === '') {
    return restoreResult(
      'noteDraft',
      true,
      false,
      'lost',
      'draft-lost',
      bodyBefore,
      bodyAfter,
      { ...extra, overwritten: true },
    )
  }
  if (bodyBefore === '' && bodyAfter !== '') {
    return restoreResult(
      'noteDraft',
      true,
      false,
      'changed',
      'draft-appeared',
      bodyBefore,
      bodyAfter,
      extra,
    )
  }
  const serverNote = options.serverNote
  if (serverNote && typeof serverNote.body === 'string' && bodyAfter === serverNote.body) {
    const serverRevisionMoved =
      Number.isFinite(serverNote.revision) &&
      revisionBefore !== null &&
      serverNote.revision > revisionBefore
    return restoreResult(
      'noteDraft',
      true,
      false,
      'content-revised',
      'server-revision-adopted',
      bodyBefore,
      bodyAfter,
      {
        ...extra,
        overwritten: true,
        revisionChanged: revisionChanged || serverRevisionMoved,
        revision: {
          before: revisionBefore,
          after:
            revisionAfter !== null && Number.isFinite(serverNote.revision)
              ? Math.max(revisionAfter, serverNote.revision)
              : (revisionAfter ?? finiteOrNull(serverNote.revision)),
        },
      },
    )
  }
  return restoreResult(
    'noteDraft',
    true,
    false,
    'overwritten',
    'draft-overwritten',
    bodyBefore,
    bodyAfter,
    { ...extra, overwritten: true },
  )
}

function describeFocus(before, after) {
  const focusBefore = before.focus
  const focusAfter = after.focus
  if (!focusBefore) {
    return unobservable('focus', 'focus-not-observed', focusBefore, focusAfter)
  }
  if (sameJson(focusBefore, focusAfter)) {
    return restoreResult('focus', true, true, 'restored', 'focus-matches', focusBefore, focusAfter)
  }
  return restoreResult('focus', true, false, 'changed', 'focus-moved', focusBefore, focusAfter)
}

function describeSelection(before, after) {
  const selBefore = before.selection
  const selAfter = after.selection
  if (!selBefore || selBefore.source === 'none') {
    return unobservable('selection', 'no-selection', selBefore, selAfter)
  }
  if (sameJson(selBefore, selAfter)) {
    return restoreResult(
      'selection',
      true,
      true,
      'restored',
      'selection-matches',
      selBefore,
      selAfter,
    )
  }
  return restoreResult(
    'selection',
    true,
    false,
    'changed',
    'selection-moved',
    selBefore,
    selAfter,
    {
      delta: {
        start: Number.isFinite(selBefore.start) && Number.isFinite(selAfter.start) ? selAfter.start - selBefore.start : null,
        end: Number.isFinite(selBefore.end) && Number.isFinite(selAfter.end) ? selAfter.end - selBefore.end : null,
      },
    },
  )
}

function practiceSummary(practice) {
  return {
    questionNumber: practice.questionNumber,
    itemCount: practice.itemCount,
    options: practice.options,
    hintVisible: practice.hintVisible,
    hintDraftExposed: practice.hintDraftExposed,
  }
}

function describePractice(before, after) {
  const practiceBefore = before.practice
  const practiceAfter = after.practice
  const beforeOut = practiceSummary(practiceBefore)
  const afterOut = practiceSummary(practiceAfter)
  if (!practiceBefore.applicable) {
    return unobservable('practice', 'practice-not-applicable', beforeOut, afterOut)
  }
  if (!practiceBefore.packPresent || !practiceAfter.packPresent) {
    const reason = practiceAfter.blockedReason ?? practiceBefore.blockedReason ?? 'no-pack'
    return unobservable('practice', `practice-blocked:${reason}`, beforeOut, afterOut)
  }
  if (practiceBefore.questionNumber !== practiceAfter.questionNumber) {
    return restoreResult(
      'practice',
      true,
      false,
      'changed',
      'question-moved',
      beforeOut,
      afterOut,
      {
        delta: {
          questionNumber:
            practiceAfter.questionNumber !== null && practiceBefore.questionNumber !== null
              ? practiceAfter.questionNumber - practiceBefore.questionNumber
              : null,
        },
      },
    )
  }
  if (
    practiceBefore.itemCount !== practiceAfter.itemCount ||
    !sameJson(practiceBefore.options, practiceAfter.options)
  ) {
    return restoreResult(
      'practice',
      true,
      false,
      'changed',
      'options-moved',
      beforeOut,
      afterOut,
      { delta: { optionCount: practiceAfter.options.length - practiceBefore.options.length } },
    )
  }
  const exposureBefore =
    (practiceBefore.hintVisible ? 1 : 0) + (practiceBefore.hintDraftExposed ? 1 : 0)
  const exposureAfter =
    (practiceAfter.hintVisible ? 1 : 0) + (practiceAfter.hintDraftExposed ? 1 : 0)
  if (exposureBefore !== exposureAfter) {
    return restoreResult(
      'practice',
      true,
      false,
      'changed',
      exposureAfter < exposureBefore ? 'hint-exposure-lost' : 'hint-exposure-changed',
      beforeOut,
      afterOut,
    )
  }
  return restoreResult(
    'practice',
    true,
    true,
    'restored',
    'practice-matches',
    beforeOut,
    afterOut,
  )
}

// One dimension of `before` against the same dimension of `after`.
export function describeDimensionRestore(dimension, before, after, options = {}) {
  switch (dimension) {
    case 'view': {
      if (!before.view) {
        return unobservable('view', 'view-not-observed', before.view, after.view)
      }
      if (before.view === after.view) {
        return restoreResult('view', true, true, 'restored', 'view-matches', before.view, after.view)
      }
      return restoreResult('view', true, false, 'changed', 'view-changed', before.view, after.view)
    }
    case 'sourceAnchor':
      return describeSourceAnchor(before, after, options)
    case 'noteDraft':
      return describeNoteDraft(before, after, options)
    case 'focus':
      return describeFocus(before, after)
    case 'selection':
      return describeSelection(before, after)
    case 'practice':
      return describePractice(before, after)
    default:
      throw new Error(`unknown restore dimension: ${dimension}`)
  }
}

// What a return did to every retained dimension, and the outcome that follows.
export function describeReturn({ before, after, options = {}, ...rest }) {
  const merged = { ...options, ...rest }
  const dimensions = {}
  for (const dimension of RESTORE_DIMENSIONS) {
    dimensions[dimension] = describeDimensionRestore(dimension, before, after, merged)
  }
  const observable = RESTORE_DIMENSIONS.filter((name) => dimensions[name].observable === true)
  const unobservableNames = RESTORE_DIMENSIONS.filter((name) => dimensions[name].observable !== true)
  const restoredNames = observable.filter((name) => dimensions[name].restored === true)
  const notRestored = observable.filter((name) => dimensions[name].restored !== true)
  let outcome
  if (observable.length === 0) outcome = 'unobservable'
  else if (notRestored.length === 0) outcome = 'restored'
  else if (restoredNames.length > 0) outcome = 'partial'
  else outcome = 'not-restored'

  const contentRevision =
    dimensions.noteDraft.kind === 'content-revised'
      ? {
          revisionBefore: dimensions.noteDraft.revision?.before ?? null,
          revisionAfter: dimensions.noteDraft.revision?.after ?? null,
          bodyBefore: dimensions.noteDraft.before,
          bodyAfter: dimensions.noteDraft.after,
          overwritten: dimensions.noteDraft.overwritten === true,
        }
      : null

  return {
    outcome,
    dimensions,
    restored: restoredNames,
    notRestored,
    unobservable: unobservableNames,
    contentRevised: contentRevision !== null,
    contentRevision,
  }
}

// Displacement of stable landmarks between two facts, in CSS pixels.
export function measureLayoutShift(before, after, options = {}) {
  const tolerancePx = options.tolerancePx ?? DEFAULT_LAYOUT_TOLERANCE_PX
  const names = ['viewBody', 'tabStrip', 'sourcePanel', 'noteTextarea', 'focused']
  const landmarks = []
  let maxShiftPx = 0
  for (const name of names) {
    const rectBefore = before?.layout?.[name] ?? null
    const rectAfter = after?.layout?.[name] ?? null
    if (!rectBefore || !rectAfter) {
      landmarks.push({ name, shiftPx: null, reason: 'missing' })
      continue
    }
    const deltas = ['top', 'bottom', 'left', 'right', 'width', 'height']
      .map((edge) => {
        const a = Number(rectBefore[edge])
        const b = Number(rectAfter[edge])
        return Number.isFinite(a) && Number.isFinite(b) ? Math.abs(b - a) : 0
      })
    const shiftPx = Math.round(Math.max(...deltas) * 100) / 100
    maxShiftPx = Math.max(maxShiftPx, shiftPx)
    landmarks.push({ name, shiftPx })
  }
  return {
    maxShiftPx,
    withinTolerance: maxShiftPx <= tolerancePx,
    tolerancePx,
    landmarks,
  }
}

// First frame at/after `fromMs` where each named dimension matches the baseline.
export function firstRestoredMs(samples = [], options = {}) {
  const { fromMs, toMs, baseline, dimensions = ['view', 'noteDraft'] } = options
  const window = samples.filter(
    (sample) =>
      Number.isFinite(sample.tMs) &&
      sample.tMs >= fromMs &&
      (!Number.isFinite(toMs) || sample.tMs <= toMs),
  )
  const byDimension = {}
  for (const dimension of dimensions) {
    let matched = null
    for (const sample of window) {
      const result = describeDimensionRestore(dimension, baseline, sample.state, options)
      if (result.observable === true && result.restored === true) {
        matched = sample.tMs - fromMs
        break
      }
    }
    byDimension[dimension] = matched
  }
  const times = dimensions.map((dimension) => byDimension[dimension])
  const allRestoredAtMs =
    dimensions.length > 0 && times.every((value) => Number.isFinite(value))
      ? Math.max(...times)
      : null
  return { fromMs, byDimension, allRestoredAtMs, sampleCount: window.length }
}

// Trusted presses and driver markers into one sorted event list.
export function buildEventTimeline(activations = [], markers = []) {
  const events = []
  for (const event of activations) {
    if (!event || event.isTrusted !== true) continue
    if (event.onViewTab?.viewId) {
      events.push({
        atMs: event.atMs,
        kind: 'active-navigation',
        label: `view:${event.onViewTab.viewId}`,
        trusted: true,
        detail: { viewId: event.onViewTab.viewId, type: event.type },
      })
      continue
    }
    if (event.onThreadLink?.threadId) {
      events.push({
        atMs: event.atMs,
        kind: 'active-navigation',
        label: `thread:${event.onThreadLink.threadId}`,
        trusted: true,
        detail: { threadId: event.onThreadLink.threadId, type: event.type },
      })
      continue
    }
    if (event.onSourceToggle || event.onSourceClose) {
      events.push({
        atMs: event.atMs,
        kind: 'active-navigation',
        label: event.onSourceToggle ? 'source-toggle' : 'source-close',
        trusted: true,
        detail: { type: event.type },
      })
      continue
    }
    if (event.inNoteTextarea || event.type === 'keydown') {
      events.push({
        atMs: event.atMs,
        kind: 'active-input',
        label: event.key ? `key:${event.key}` : `input:${event.type}`,
        trusted: true,
        detail: { key: event.key ?? null, type: event.type },
      })
    }
  }
  for (const marker of markers) {
    if (!marker || !Number.isFinite(marker.atMs)) continue
    const rawKind = marker.kind
    const kind =
      rawKind === 'late-arrival' || rawKind === 'background-late'
        ? 'background-late'
        : rawKind === 'content-revision'
          ? 'content-revision'
          : 'marker'
    events.push({
      atMs: marker.atMs,
      kind,
      label: marker.label ?? '',
      trusted: false,
      detail: marker.detail ?? null,
    })
  }
  return events
    .map((event, index) => ({ event, index }))
    .sort((a, b) => a.event.atMs - b.event.atMs || a.index - b.index)
    .map(({ event }) => event)
}

// Which cause explains a window of observations, with content revision first.
export function classifyWindowChange({ fromMs, toMs, events = [], contentRevision = false } = {}) {
  const evidence = events.filter(
    (event) => Number.isFinite(event.atMs) && event.atMs >= fromMs && event.atMs <= toMs,
  )
  const kinds = new Set(evidence.map((event) => event.kind))
  let cause = 'unexplained'
  if (contentRevision || kinds.has('content-revision')) cause = 'content-revision'
  else if (kinds.has('active-navigation')) cause = 'active-navigation'
  else if (kinds.has('background-late')) cause = 'background-late'
  else if (kinds.has('active-input')) cause = 'active-input'
  return { cause, window: { fromMs, toMs }, evidence }
}

// A late background read must leave everything the learner is holding alone.
export function judgeBackgroundArrival({
  before,
  after,
  arrival = null,
  tolerancePx = DEFAULT_LAYOUT_TOLERANCE_PX,
  scrollTolerancePx = DEFAULT_SCROLL_TOLERANCE_PX,
} = {}) {
  const rawBefore = before && before.scope ? before : null
  const rawAfter = after && after.scope ? after : null
  const beforeState = rawBefore ? extractState(rawBefore) : before
  const afterState = rawAfter ? extractState(rawAfter) : after

  const violations = []
  if (beforeState.view !== afterState.view) violations.push('view-changed')

  const noteResult = describeDimensionRestore('noteDraft', beforeState, afterState, {})
  if (noteResult.kind === 'lost') violations.push('draft-lost')
  else if (
    noteResult.kind === 'overwritten' ||
    noteResult.kind === 'changed' ||
    noteResult.kind === 'content-revised'
  ) {
    violations.push('draft-changed')
  }

  if (!sameJson(beforeState.focus, afterState.focus)) violations.push('focus-stolen')
  if (!sameJson(beforeState.selection, afterState.selection)) violations.push('selection-lost')

  const sourceResult = describeDimensionRestore('sourceAnchor', beforeState, afterState, {
    scrollTolerancePx,
  })
  if (sourceResult.observable === true && sourceResult.restored !== true) {
    violations.push('source-moved')
  }

  const shift = rawBefore && rawAfter
    ? measureLayoutShift(rawBefore, rawAfter, { tolerancePx })
    : { maxShiftPx: 0, withinTolerance: true, landmarks: [] }
  if (!shift.withinTolerance) violations.push('layout-shifted')

  return {
    observed: true,
    arrival: arrival ?? null,
    inert: violations.length === 0,
    violations,
    layoutShiftPx: shift.maxShiftPx,
    layout: shift,
    note: noteResult.kind,
    source: sourceResult.kind,
  }
}

function pathOf(value) {
  if (typeof value !== 'string') return ''
  const withoutQuery = value.split('?')[0].split('#')[0]
  return withoutQuery.startsWith('/') ? withoutQuery : `/${withoutQuery}`
}

function writePatternMatches(pattern, write) {
  const space = pattern.indexOf(' ')
  if (space < 0) return false
  const method = pattern.slice(0, space).toUpperCase()
  const rawPath = pattern.slice(space + 1).trim()
  if (method !== write.method) return false
  const escaped = rawPath
    .replace(/[.+?^${}()|[\]\\]/g, '\\$&')
    .replace(/\*/g, '[^/]*')
  return new RegExp(`^${escaped}$`).test(write.path)
}

// Browser request log into expected writes, unexpected writes and model calls.
export function auditRequests(requests = [], options = {}) {
  const expectedWrites = options.expectedWrites ?? []
  const origin = options.origin ?? null
  const writes = []
  const externalRequests = []
  const modelCalls = []
  const unexpectedWrites = []
  let expectedWriteCount = 0

  for (const request of requests) {
    const method = String(request.method ?? 'GET').toUpperCase()
    const path = pathOf(request.path ?? request.url ?? '')
    const originOfRequest = request.origin ?? null
    const normalized = { method, path, url: request.url ?? null, origin: originOfRequest }
    if (origin && originOfRequest && originOfRequest !== origin) {
      externalRequests.push(normalized)
      continue
    }
    if (method === 'GET' || method === 'HEAD' || method === 'OPTIONS') continue
    writes.push(normalized)
    if (method === 'POST' && MODEL_CALL_PATTERNS.some((pattern) => pattern.test(path))) {
      modelCalls.push(normalized)
      continue
    }
    const matched = expectedWrites.filter((pattern) => writePatternMatches(pattern, normalized))
    if (matched.length > 0) expectedWriteCount += 1
    else unexpectedWrites.push(normalized)
  }

  return {
    total: requests.length,
    writes,
    expectedWriteCount,
    unexpectedWrites,
    modelCalls,
    externalRequests,
  }
}

function medianOf(values) {
  const finite = values.filter((value) => Number.isFinite(value)).sort((a, b) => a - b)
  if (finite.length === 0) return null
  const middle = Math.floor(finite.length / 2)
  return finite.length % 2 === 1 ? finite[middle] : (finite[middle - 1] + finite[middle]) / 2
}

// Aggregate a series of switch reports, keeping every denominator explicit.
export function summariseSwitchReports(reports = []) {
  const runs = reports.length
  const byOutcome = {}
  for (const report of reports) {
    const outcome = report?.outcome ?? 'unknown'
    byOutcome[outcome] = (byOutcome[outcome] ?? 0) + 1
  }

  const dimensions = {}
  for (const dimension of RESTORE_DIMENSIONS) {
    const entries = reports
      .map((report) => report?.dimensions?.[dimension])
      .filter((entry) => entry && typeof entry === 'object')
    const observableEntries = entries.filter((entry) => entry.observable === true)
    const restored = observableEntries.filter((entry) => entry.restored === true).length
    const unobservableEntries = entries.filter((entry) => entry.observable !== true)
    dimensions[dimension] = {
      observations: entries.length,
      observableAttempts: observableEntries.length,
      restored,
      notRestored: observableEntries.length - restored,
      unobservable: unobservableEntries.length,
      successRate: observableEntries.length > 0 ? restored / observableEntries.length : null,
      notObservableReasons: [
        ...new Set(unobservableEntries.map((entry) => entry.reason).filter(Boolean)),
      ].sort(),
    }
  }

  const restoreMs = {}
  for (const dimension of RESTORE_DIMENSIONS) {
    const all = reports
      .map((report) => report?.restoreMs?.[dimension])
      .map((value) => (Number.isFinite(value) ? value : null))
    const finite = all.filter((value) => Number.isFinite(value))
    restoreMs[dimension] = {
      all,
      min: finite.length ? Math.min(...finite) : null,
      median: medianOf(all),
      max: finite.length ? Math.max(...finite) : null,
    }
  }
  const allRestoredValues = reports.map((report) =>
    Number.isFinite(report?.restoreMs?.allRestoredAtMs) ? report.restoreMs.allRestoredAtMs : null,
  )
  restoreMs.allRestoredAtMs = {
    all: allRestoredValues,
    median: medianOf(allRestoredValues),
    observed: allRestoredValues.filter((value) => Number.isFinite(value)).length,
  }

  const lateReports = reports.filter((report) => report?.lateArrival?.observed === true)
  const lateArrival = {
    attempts: lateReports.length,
    inert: lateReports.filter((report) => report.lateArrival.inert === true).length,
    violations: lateReports.filter((report) => report.lateArrival.inert !== true).length,
    violationDetails: lateReports.flatMap((report) => report.lateArrival.violations ?? []),
    layoutShiftPx: lateReports
      .map((report) => report.lateArrival.layoutShiftPx)
      .filter((value) => Number.isFinite(value)),
  }

  const requests = reports.flatMap((report) => report?.requests ?? [])
  const expectedWrites = [...new Set(reports.flatMap((report) => report?.expectedWrites ?? []))]
  const audit = auditRequests(requests, { expectedWrites })

  const layoutShifts = reports
    .map((report) => report?.layoutShiftPx)
    .filter((value) => Number.isFinite(value))
  const restoredCount = byOutcome.restored ?? 0

  return {
    runs,
    byOutcome,
    successRate: {
      restored: restoredCount,
      denominator: runs,
      rate: runs > 0 ? restoredCount / runs : null,
    },
    dimensions,
    restoreMs,
    lateArrival,
    layoutShift: {
      runs: layoutShifts.length,
      maxShiftPx: layoutShifts.length ? Math.max(...layoutShifts) : null,
      shiftedRuns: layoutShifts.filter((value) => value > DEFAULT_LAYOUT_TOLERANCE_PX).length,
    },
    draftLoss: {
      runs: reports.filter((report) => report?.dimensions?.noteDraft?.kind === 'lost').length,
    },
    draftOverwrite: {
      runs: reports.filter((report) => report?.dimensions?.noteDraft?.overwritten === true).length,
    },
    contentRevision: {
      runs: reports.filter((report) => report?.contentRevised === true).length,
    },
    modelCalls: audit.modelCalls.length,
    unexpectedWrites: audit.unexpectedWrites.length,
    expectedWriteCount: audit.expectedWriteCount,
    externalRequests: audit.externalRequests.length,
    notObservable: RESTORE_DIMENSIONS.filter(
      (dimension) => dimensions[dimension].observableAttempts === 0,
    ),
    failedRuns: reports.filter((report) => (report?.diagnostics?.pageErrors?.length ?? 0) > 0).length,
  }
}
