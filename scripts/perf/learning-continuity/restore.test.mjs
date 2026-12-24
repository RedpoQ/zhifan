// Deterministic cases for the state-switching and restore observations (#1245).
//
// These run in plain node with no DOM and no browser. Every fact shape used here
// is the one `state-probe.mjs` collects in the page and `switch-journey.mjs`
// hands to `restore.mjs`; the journey itself only presses controls and records
// facts, the accounting below is what turns facts into a baseline.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  auditRequests,
  buildEventTimeline,
  classifyWindowChange,
  describeDimensionRestore,
  describeReturn,
  extractState,
  firstRestoredMs,
  framesToStateSamples,
  judgeBackgroundArrival,
  measureLayoutShift,
  summariseSwitchReports,
} from './restore.mjs'

const rect = (top, height = 40) => ({
  top,
  bottom: top + height,
  left: 40,
  right: 900,
  width: 860,
  height,
})

function noteFacts(overrides = {}) {
  return {
    textareaPresent: true,
    value: '循环边界要写清。',
    revision: 3,
    saveStatusText: '已自动保存',
    dirty: false,
    conflict: false,
    storedView: 'pitfall',
    persistedDrafts: [
      { noteId: 'note-a', body: '循环边界要写清。', baseRevision: 3, updatedAt: 100 },
    ],
    ...overrides,
  }
}

function facts(overrides = {}) {
  const base = {
    scope: { page: 'workbench', route: '/threads/t-a', threadId: 't-a', threadRevision: 5 },
    view: { active: 'pitfall', tabs: [{ id: 'model', selected: false }, { id: 'quiz', selected: false }, { id: 'pitfall', selected: true }] },
    source: { panelOpen: false, statusAttr: null, blockCount: 0, scrollTop: 0, topBlock: null, skeletonPresent: false },
    explainer: { state: 'blocked', reason: 'no_profile', readingPresent: false, stepPrefix: null },
    practice: { applicable: false, packPresent: false, questionNumber: null, itemCount: 0, options: [], hintVisible: false, hintDraftExposed: null, blockedReason: null },
    note: noteFacts(),
    focus: {
      active: {
        tag: 'textarea',
        id: 'artifact-note-body',
        testId: null,
        ariaLabel: '坑点笔记正文',
        role: null,
        insideWorkbench: true,
      },
    },
    selection: { source: 'textarea', start: 2, end: 6, direction: 'backward', collapsed: false, textPrefix: '边界要写' },
    layout: { viewBody: rect(60, 700), tabStrip: rect(20, 32), sourcePanel: null, noteTextarea: rect(120, 240), focused: rect(120, 240) },
  }
  return {
    ...base,
    ...overrides,
    source: { ...base.source, ...(overrides.source ?? {}) },
    note: { ...base.note, ...(overrides.note ?? {}) },
    practice: { ...base.practice, ...(overrides.practice ?? {}) },
    focus: { ...base.focus, ...(overrides.focus ?? {}) },
    selection: { ...base.selection, ...(overrides.selection ?? {}) },
    layout: { ...base.layout, ...(overrides.layout ?? {}) },
  }
}

function sourceOpen(scrollTop = 420, blockId = 'block-4', prefix = '每次比较把候选区间减半', step = 4) {
  return {
    panelOpen: true,
    statusAttr: 'loaded',
    blockCount: 8,
    scrollTop,
    topBlock: { blockId, textPrefix: prefix, topPx: 8 },
    step: { current: step, total: 8 },
    skeletonPresent: false,
  }
}

// --- frames -> state samples ------------------------------------------------

test('deduplicated frames carry the last facts forward as state samples', () => {
  const first = facts()
  const second = facts({ view: { ...first.view, active: 'model' } })
  const samples = framesToStateSamples([
    { tMs: 10, facts: first },
    { tMs: 26 },
    { tMs: 42, facts: second },
    { tMs: 58 },
  ])
  assert.equal(samples.length, 4)
  assert.deepEqual(samples.map((s) => s.tMs), [10, 26, 42, 58])
  assert.equal(samples[0].state.view, 'pitfall')
  assert.equal(samples[1].state.view, 'pitfall')
  assert.equal(samples[2].state.view, 'model')
  assert.equal(samples[3].state.view, 'model')
})

test('extractState keeps thread identity, anchors, note draft and practice facts', () => {
  const state = extractState(
    facts({
      source: sourceOpen(),
      note: noteFacts({ value: '新草稿', revision: 4 }),
      practice: {
        applicable: true,
        packPresent: true,
        questionNumber: 2,
        itemCount: 3,
        options: [
          { key: 'A', label: 'A. 左闭右开', picked: true },
          { key: 'B', label: 'B. 左闭右闭', picked: false },
        ],
        hintVisible: true,
        hintDraftExposed: true,
        blockedReason: null,
      },
    }),
  )
  assert.equal(state.threadId, 't-a')
  assert.equal(state.threadRevision, 5)
  assert.equal(state.view, 'pitfall')
  assert.equal(state.sourceAnchor.panelOpen, true)
  assert.equal(state.sourceAnchor.blockId, 'block-4')
  assert.equal(state.sourceAnchor.scrollTop, 420)
  assert.equal(state.noteDraft.body, '新草稿')
  assert.equal(state.noteDraft.revision, 4)
  assert.equal(state.practice.questionNumber, 2)
  assert.deepEqual(state.practice.options.map((o) => o.key), ['A', 'B'])
  assert.equal(state.practice.hintVisible, true)
  assert.equal(state.practice.hintDraftExposed, true)
  assert.equal(state.explainer.stepPrefix, null)
})

test('extractState keeps the explainer step readout as its own observable field', () => {
  const state = extractState(
    facts({
      explainer: {
        state: 'available',
        reason: null,
        readingPresent: true,
        stepPrefix: '步骤 2 / 4 · 比较中点',
      },
    }),
  )
  assert.equal(state.explainer.stepPrefix, '步骤 2 / 4 · 比较中点')
})

// --- per-dimension restore --------------------------------------------------

test('a view restored to the same id is restored; a different view is a change', () => {
  const before = extractState(facts())
  const same = extractState(facts())
  const moved = extractState(facts({ view: { ...facts().view, active: 'model' } }))

  const restored = describeDimensionRestore('view', before, same)
  assert.equal(restored.observable, true)
  assert.equal(restored.restored, true)
  assert.equal(restored.kind, 'restored')

  const changed = describeDimensionRestore('view', before, moved)
  assert.equal(changed.observable, true)
  assert.equal(changed.restored, false)
  assert.equal(changed.kind, 'changed')
  assert.equal(changed.before, 'pitfall')
  assert.equal(changed.after, 'model')
})

test('source reading restores only when the paragraph anchor and scroll match', () => {
  const before = extractState(facts({ source: sourceOpen(420, 'block-4') }))
  const same = extractState(facts({ source: sourceOpen(421, 'block-4') }))
  const scrolled = extractState(facts({ source: sourceOpen(0, 'block-4') }))
  const otherParagraph = extractState(facts({ source: sourceOpen(420, 'block-1') }))
  const closed = extractState(facts({ source: { panelOpen: false } }))

  assert.equal(describeDimensionRestore('sourceAnchor', before, same).restored, true)

  const moved = describeDimensionRestore('sourceAnchor', before, scrolled)
  assert.equal(moved.restored, false)
  assert.equal(moved.kind, 'changed')
  assert.equal(moved.reason, 'scroll-moved')
  assert.equal(moved.delta.scrollTop, -420)

  const paragraph = describeDimensionRestore('sourceAnchor', before, otherParagraph)
  assert.equal(paragraph.restored, false)
  assert.equal(paragraph.reason, 'anchor-moved')

  const panel = describeDimensionRestore('sourceAnchor', before, closed)
  assert.equal(panel.restored, false)
  assert.equal(panel.reason, 'panel-closed')

  const wasClosed = describeDimensionRestore(
    'sourceAnchor',
    extractState(facts()),
    extractState(facts()),
  )
  assert.equal(wasClosed.observable, false)
  assert.equal(wasClosed.reason, 'panel-was-closed')
})

test('the source reading step is part of the restored anchor state', () => {
  const before = extractState(facts({ source: sourceOpen(420, 'block-4', '每次比较把候选区间减半', 4) }))
  const sameStep = extractState(facts({ source: sourceOpen(420, 'block-4', '每次比较把候选区间减半', 4) }))
  const firstStep = extractState(facts({ source: sourceOpen(420, 'block-4', '每次比较把候选区间减半', 1) }))

  assert.equal(describeDimensionRestore('sourceAnchor', before, sameStep).restored, true)

  const moved = describeDimensionRestore('sourceAnchor', before, firstStep)
  assert.equal(moved.restored, false)
  assert.equal(moved.reason, 'step-moved')
  assert.equal(moved.delta.stepCurrent, -3)
  assert.equal(moved.before.stepCurrent, 4)
  assert.equal(moved.after.stepCurrent, 1)
})

test('a saved draft survives when the body and revision are unchanged', () => {
  const before = extractState(facts({ note: noteFacts() }))
  const after = extractState(facts({ note: noteFacts() }))
  const result = describeDimensionRestore('noteDraft', before, after)
  assert.equal(result.observable, true)
  assert.equal(result.restored, true)
  assert.equal(result.kind, 'restored')
  assert.equal(result.revisionChanged, false)
})

test('a draft emptied by a return is lost, not merely changed', () => {
  const before = extractState(facts({ note: noteFacts() }))
  const after = extractState(
    facts({ note: noteFacts({ value: '', persistedDrafts: [], revision: 3, saveStatusText: '未写' }) }),
  )
  const result = describeDimensionRestore('noteDraft', before, after)
  assert.equal(result.restored, false)
  assert.equal(result.kind, 'lost')
  assert.equal(result.reason, 'draft-lost')
})

test('a draft replaced by a newer server revision is reported as content-revised, with what was observed', () => {
  const before = extractState(facts({ note: noteFacts({ value: '本地草稿', revision: 3 }) }))
  const revisedBody = '本地草稿\n- 外部版本追加（换版）'
  const after = extractState(
    facts({
      note: noteFacts({
        value: revisedBody,
        revision: 4,
        persistedDrafts: [{ noteId: 'note-a', body: before.noteDraft.body, baseRevision: 3, updatedAt: 100 }],
      }),
    }),
  )
  const result = describeDimensionRestore('noteDraft', before, after, {
    serverNote: { body: revisedBody, revision: 4 },
  })
  assert.equal(result.restored, false)
  assert.equal(result.kind, 'content-revised')
  assert.equal(result.revisionChanged, true)
  assert.equal(result.overwritten, true)
  assert.equal(result.reason, 'server-revision-adopted')
  assert.equal(result.before, '本地草稿')
  assert.equal(result.after, revisedBody)
  assert.equal(result.revision.before, 3)
  assert.equal(result.revision.after, 4)
})

test('a draft changed while the server revision did not move is overwritten with no revision cause', () => {
  const before = extractState(facts({ note: noteFacts({ value: '本地草稿', revision: 3 }) }))
  const after = extractState(facts({ note: noteFacts({ value: '别的内容', revision: 3 }) }))
  const result = describeDimensionRestore('noteDraft', before, after)
  assert.equal(result.kind, 'overwritten')
  assert.equal(result.restored, false)
  assert.equal(result.revisionChanged, false)
})

test('focus and selection restore only on the exact same target and range', () => {
  const before = extractState(facts())
  const same = extractState(facts())
  const elsewhere = extractState(
    facts({ focus: { active: { tag: 'button', id: null, testId: 'workbench-view-pitfall', ariaLabel: null, role: 'tab', insideWorkbench: true } } }),
  )
  assert.equal(describeDimensionRestore('focus', before, same).restored, true)
  const moved = describeDimensionRestore('focus', before, elsewhere)
  assert.equal(moved.restored, false)
  assert.equal(moved.reason, 'focus-moved')

  const collapsed = extractState(facts({ selection: { ...facts().selection, collapsed: true, start: 6, end: 6 } }))
  assert.equal(describeDimensionRestore('selection', before, same).restored, true)
  const lostSelection = describeDimensionRestore('selection', before, collapsed)
  assert.equal(lostSelection.restored, false)
  assert.equal(lostSelection.kind, 'changed')
  assert.equal(lostSelection.reason, 'selection-moved')
})

test('practice without a pack is unobservable with its reason, never counted as restored', () => {
  const before = extractState(
    facts({ practice: { applicable: true, packPresent: false, blockedReason: 'no_profile' } }),
  )
  const after = extractState(
    facts({ practice: { applicable: true, packPresent: false, blockedReason: 'no_profile' } }),
  )
  const result = describeDimensionRestore('practice', before, after)
  assert.equal(result.observable, false)
  assert.equal(result.restored, null)
  assert.equal(result.kind, 'unobservable')
  assert.equal(result.reason, 'practice-blocked:no_profile')
})

test('practice restores question number, options and hint exposure together', () => {
  const pack = {
    applicable: true,
    packPresent: true,
    questionNumber: 2,
    itemCount: 3,
    options: [
      { key: 'A', label: 'A. 左闭右开', picked: true },
      { key: 'B', label: 'B. 左闭右闭', picked: false },
    ],
    hintVisible: true,
    hintDraftExposed: true,
    blockedReason: null,
  }
  const before = extractState(facts({ practice: pack }))
  const same = extractState(facts({ practice: pack }))
  const otherQuestion = extractState(facts({ practice: { ...pack, questionNumber: 3 } }))
  const hintLost = extractState(facts({ practice: { ...pack, hintVisible: false, hintDraftExposed: false } }))
  const pickLost = extractState(
    facts({ practice: { ...pack, options: [{ key: 'A', label: 'A. 左闭右开', picked: false }, pack.options[1]] } }),
  )

  assert.equal(describeDimensionRestore('practice', before, same).restored, true)

  const number = describeDimensionRestore('practice', before, otherQuestion)
  assert.equal(number.restored, false)
  assert.equal(number.reason, 'question-moved')
  assert.equal(number.delta.questionNumber, 1)

  const hint = describeDimensionRestore('practice', before, hintLost)
  assert.equal(hint.restored, false)
  assert.equal(hint.reason, 'hint-exposure-lost')

  const picks = describeDimensionRestore('practice', before, pickLost)
  assert.equal(picks.restored, false)
  assert.equal(picks.reason, 'options-moved')
})

// --- return outcome ---------------------------------------------------------

test('a return is restored only when every observable retained dimension came back', () => {
  const before = extractState(facts())
  const same = extractState(facts())
  const full = describeReturn({ before, after: same })
  assert.equal(full.outcome, 'restored')
  assert.deepEqual(full.notRestored, [])
  assert.ok(full.unobservable.includes('practice'))

  const focusLost = extractState(
    facts({ focus: { active: { tag: 'body', id: null, testId: null, ariaLabel: null, role: null, insideWorkbench: false } } }),
  )
  const partial = describeReturn({ before, after: focusLost })
  assert.equal(partial.outcome, 'partial')
  assert.deepEqual(partial.notRestored, ['focus'])
  assert.equal(partial.dimensions.focus.restored, false)
})

test('content revision is surfaced on the return even when the view came back', () => {
  const before = extractState(facts({ note: noteFacts({ value: '本地草稿', revision: 3 }) }))
  const revisedBody = '本地草稿\n- 外部版本追加（换版）'
  const after = extractState(facts({ note: noteFacts({ value: revisedBody, revision: 4 }) }))
  const report = describeReturn({
    before,
    after,
    serverNote: { body: revisedBody, revision: 4 },
  })
  assert.equal(report.contentRevised, true)
  assert.equal(report.dimensions.noteDraft.kind, 'content-revised')
  assert.equal(report.contentRevision.revisionBefore, 3)
  assert.equal(report.contentRevision.revisionAfter, 4)
})

// --- layout shift -----------------------------------------------------------

test('layout shift measures landmark displacement in px and flags movement beyond tolerance', () => {
  const before = facts()
  const after = facts({
    layout: {
      viewBody: rect(60, 700),
      tabStrip: rect(20, 32),
      sourcePanel: null,
      noteTextarea: rect(156, 240),
      focused: rect(156, 240),
    },
  })
  const shift = measureLayoutShift(before, after, { tolerancePx: 8 })
  assert.equal(shift.maxShiftPx, 36)
  assert.equal(shift.withinTolerance, false)
  assert.equal(shift.landmarks.find((l) => l.name === 'noteTextarea').shiftPx, 36)
  assert.equal(shift.landmarks.find((l) => l.name === 'tabStrip').shiftPx, 0)

  const stable = measureLayoutShift(before, facts(), { tolerancePx: 8 })
  assert.equal(stable.maxShiftPx, 0)
  assert.equal(stable.withinTolerance, true)
})

// --- restore timing ---------------------------------------------------------

test('restore time is the first frame after the return activation that matches the baseline', () => {
  const baseline = extractState(facts())
  const wrongView = facts({ view: { ...facts().view, active: 'model' } })
  const samples = [
    { tMs: 100, state: extractState(wrongView) },
    { tMs: 150, state: extractState(facts()) },
    { tMs: 210, state: extractState(facts({ note: noteFacts({ value: '本地草稿', revision: 3 }) })) },
  ]
  const timing = firstRestoredMs(samples, {
    fromMs: 120,
    baseline,
    dimensions: ['view', 'noteDraft'],
  })
  assert.equal(timing.byDimension.view, 30)
  assert.equal(timing.byDimension.noteDraft, 30)
  assert.equal(timing.allRestoredAtMs, 30)

  const never = firstRestoredMs(samples, {
    fromMs: 120,
    baseline: extractState(facts({ view: { ...facts().view, active: 'quiz' } })),
    dimensions: ['view', 'noteDraft'],
  })
  assert.equal(never.byDimension.view, null)
  assert.equal(never.byDimension.noteDraft, 30)
  assert.equal(never.allRestoredAtMs, null)
})

test('a frame before the return activation never counts as a restore', () => {
  const baseline = extractState(facts())
  const samples = [{ tMs: 80, state: baseline }, { tMs: 140, state: baseline }]
  const timing = firstRestoredMs(samples, { fromMs: 120, baseline, dimensions: ['view'] })
  assert.equal(timing.byDimension.view, 20)
})

// --- event timeline and causes ---------------------------------------------

test('event timeline keeps trusted navigations apart from synthetic events', () => {
  const events = buildEventTimeline(
    [
      { type: 'click', isTrusted: true, atMs: 100, onViewTab: { viewId: 'model' } },
      { type: 'click', isTrusted: false, atMs: 110, onViewTab: { viewId: 'quiz' } },
      { type: 'click', isTrusted: true, atMs: 200, onThreadLink: { threadId: 't-b' } },
      { type: 'keydown', isTrusted: true, atMs: 250, key: 'a', inNoteTextarea: true },
    ],
    [
      { atMs: 300, kind: 'late-arrival', label: '/api/study-threads/t-a/entry-extras' },
      { atMs: 350, kind: 'content-revision', label: 'note-a-external-put' },
    ],
  )
  assert.deepEqual(
    events.map((e) => [e.atMs, e.kind]),
    [
      [100, 'active-navigation'],
      [200, 'active-navigation'],
      [250, 'active-input'],
      [300, 'background-late'],
      [350, 'content-revision'],
    ],
  )
  assert.equal(events[0].label, 'view:model')
  assert.equal(events[1].detail.threadId, 't-b')
})

test('window cause prefers content revision, then active navigation, then a late background arrival', () => {
  const base = { fromMs: 0, toMs: 1000 }
  const events = buildEventTimeline(
    [{ type: 'click', isTrusted: true, atMs: 500, onThreadLink: { threadId: 't-a' } }],
    [
      { atMs: 220, kind: 'late-arrival', label: '/api/study-threads/t-a/entry-extras' },
      { atMs: 700, kind: 'content-revision', label: 'note-a-external-put' },
    ],
  )
  const revised = classifyWindowChange({ ...base, events, contentRevision: true })
  assert.equal(revised.cause, 'content-revision')

  const navigated = classifyWindowChange({
    ...base,
    events: events.filter((e) => e.kind !== 'content-revision'),
    contentRevision: false,
  })
  assert.equal(navigated.cause, 'active-navigation')

  const lateOnly = classifyWindowChange({
    ...base,
    events: events.filter((e) => e.kind === 'background-late'),
  })
  assert.equal(lateOnly.cause, 'background-late')

  const unexplained = classifyWindowChange({ ...base, events: [] })
  assert.equal(unexplained.cause, 'unexplained')
})

test('typing in the note textarea is an active input, not a restore regression', () => {
  const events = buildEventTimeline(
    [{ type: 'keydown', isTrusted: true, atMs: 300, key: 'End', inNoteTextarea: true }],
    [],
  )
  assert.equal(classifyWindowChange({ fromMs: 250, toMs: 400, events }).cause, 'active-input')
})

// --- background late arrival ------------------------------------------------

test('a late background read that leaves view, draft, focus and selection untouched is inert', () => {
  const before = facts()
  const after = facts()
  const judgement = judgeBackgroundArrival({
    before,
    after,
    arrival: { kind: 'background-late', label: '/api/study-threads/t-a/entry-extras' },
    tolerancePx: 8,
  })
  assert.equal(judgement.observed, true)
  assert.equal(judgement.inert, true)
  assert.deepEqual(judgement.violations, [])
  assert.equal(judgement.layoutShiftPx, 0)
})

test('a late background read that steals focus, changes view or overwrites the draft is a violation', () => {
  const before = facts()
  const stolen = facts({
    focus: { active: { tag: 'button', id: null, testId: 'workbench-view-model', ariaLabel: null, role: 'tab', insideWorkbench: true } },
  })
  assert.deepEqual(
    judgeBackgroundArrival({ before, after: stolen }).violations,
    ['focus-stolen'],
  )

  const viewChanged = facts({ view: { ...facts().view, active: 'model' } })
  assert.deepEqual(
    judgeBackgroundArrival({ before, after: viewChanged }).violations,
    ['view-changed'],
  )

  const draftLost = facts({ note: noteFacts({ value: '', persistedDrafts: [] }) })
  const lost = judgeBackgroundArrival({ before, after: draftLost })
  assert.ok(lost.violations.includes('draft-lost'))
  assert.equal(lost.inert, false)

  const rewritten = facts({ note: noteFacts({ value: '后台写入的内容' }) })
  assert.ok(judgeBackgroundArrival({ before, after: rewritten }).violations.includes('draft-changed'))

  const shifted = facts({
    layout: { ...before.layout, noteTextarea: rect(200, 240), focused: rect(200, 240) },
  })
  const shift = judgeBackgroundArrival({ before, after: shifted })
  assert.ok(shift.violations.includes('layout-shifted'))
  assert.equal(shift.layoutShiftPx, 80)
})

// --- request audit ----------------------------------------------------------

test('the audit allows the note save write and flags model calls and unexpected writes', () => {
  const audit = auditRequests(
    [
      { method: 'GET', path: '/api/study-threads/t-a/bootstrap', origin: 'http://127.0.0.1:4173' },
      { method: 'PUT', path: '/api/notes/note-a', origin: 'http://127.0.0.1:4173' },
    ],
    {
      origin: 'http://127.0.0.1:4173',
      expectedWrites: ['PUT /api/notes/*'],
    },
  )
  assert.equal(audit.writes.length, 1)
  assert.equal(audit.unexpectedWrites.length, 0)
  assert.equal(audit.modelCalls.length, 0)
  assert.equal(audit.expectedWriteCount, 1)
})

test('model-calling endpoints are recorded separately from ordinary writes', () => {
  const audit = auditRequests(
    [
      { method: 'POST', path: '/api/study-threads/t-a/practice-pack', origin: 'http://127.0.0.1:4173' },
      { method: 'POST', path: '/api/artifacts/explainers', origin: 'http://127.0.0.1:4173' },
      { method: 'POST', path: '/api/study-threads/open-unit', origin: 'http://127.0.0.1:4173' },
      { method: 'GET', path: '/api/health', origin: 'http://127.0.0.1:9999' },
    ],
    { origin: 'http://127.0.0.1:4173', expectedWrites: ['PUT /api/notes/*'] },
  )
  assert.equal(audit.modelCalls.length, 2)
  assert.equal(audit.unexpectedWrites.length, 1)
  assert.equal(audit.externalRequests.length, 1)
})

// --- series summary with denominators --------------------------------------

function reportWith({ outcome, dimensions, restoreMs, lateInert = true, requests = [] }) {
  return {
    outcome,
    dimensions,
    restoreMs,
    lateArrival: { observed: true, inert: lateInert, violations: lateInert ? [] : ['focus-stolen'] },
    layoutShiftPx: 0,
    requests,
    diagnostics: { pageErrors: [] },
  }
}

test('the series summary keeps explicit denominators and never counts unobservable dimensions as restored', () => {
  const restored = {
    view: { observable: true, restored: true },
    sourceAnchor: { observable: true, restored: false },
    noteDraft: { observable: true, restored: true },
    focus: { observable: true, restored: false },
    selection: { observable: true, restored: false },
    practice: { observable: false, restored: null, reason: 'practice-blocked:no_profile' },
  }
  const partial = {
    ...restored,
    view: { observable: true, restored: false },
  }
  const reports = [
    reportWith({
      outcome: 'restored',
      dimensions: restored,
      restoreMs: { view: 120, noteDraft: 120 },
      requests: [],
    }),
    reportWith({
      outcome: 'partial',
      dimensions: partial,
      restoreMs: { view: null, noteDraft: 180 },
      lateInert: false,
    }),
  ]
  const summary = summariseSwitchReports(reports)
  assert.equal(summary.runs, 2)
  assert.equal(summary.byOutcome.restored, 1)
  assert.equal(summary.byOutcome.partial, 1)
  assert.equal(summary.dimensions.view.observableAttempts, 2)
  assert.equal(summary.dimensions.view.restored, 1)
  assert.equal(summary.dimensions.view.successRate, 0.5)
  assert.equal(summary.dimensions.practice.observableAttempts, 0)
  assert.equal(summary.dimensions.practice.unobservable, 2)
  assert.equal(summary.dimensions.practice.successRate, null)
  assert.deepEqual(summary.dimensions.practice.notObservableReasons, ['practice-blocked:no_profile'])
  assert.equal(summary.restoreMs.view.all.filter((v) => v !== null).length, 1)
  assert.equal(summary.lateArrival.attempts, 2)
  assert.equal(summary.lateArrival.inert, 1)
  assert.equal(summary.lateArrival.violations, 1)
  assert.equal(summary.modelCalls, 0)
  assert.equal(summary.unexpectedWrites, 0)
  assert.deepEqual(summary.notObservable, ['practice'])
})

test('an empty series reports null rates instead of inventing a zero', () => {
  const summary = summariseSwitchReports([])
  assert.equal(summary.runs, 0)
  assert.equal(summary.successRate.rate, null)
  assert.equal(summary.successRate.denominator, 0)
  assert.equal(summary.restoreMs.view.all.length, 0)
})
