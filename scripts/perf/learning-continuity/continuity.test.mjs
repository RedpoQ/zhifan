// Deterministic cases for the LC-02 verdicts (#1242).
//
// A saved LC-02 run is `snapshot.json` + `readback.json`; these cases pin what
// every verdict means without a browser: created vs reused vs replayed, thread
// and source version, no duplicate archive, a note edit that really persisted,
// a restored state, write accounting and the before/after choice split.
import assert from 'node:assert/strict'
import { test } from 'node:test'

import {
  buildStartLearningReport,
  choiceTiming,
  classifyOpenReceipt,
  classifyWrites,
  judgeNoteEdit,
  judgeResumeState,
  normalizeSaveStatus,
  summariseStartLearning,
  verifyThreadIdentity,
} from './continuity.mjs'

const FIXTURE = ['取当前区间的中点，把目标值与中点比较，按结果舍弃一半区间，直到区间为空。']
const DOC = 'doc-1'
const UNIT = 'unit-1'
const REVISION = 'rev-7'
const SOURCE = { documentId: DOC, learningUnitId: UNIT, contentRevisionId: REVISION }

function receiptBody(status, threadId = 'thread-1', revision = 2, source = SOURCE) {
  return {
    status,
    bundle: {
      thread: {
        id: threadId,
        revision,
        sourceRef: source,
        noteId: 'note-1',
      },
    },
  }
}

function readBack(threadId = 'thread-1', revision = 2, source = SOURCE) {
  return {
    thread: {
      id: threadId,
      revision,
      sourceRef: source,
      noteId: 'note-1',
    },
  }
}

function reading(overrides = {}) {
  const viewport = { width: 1440, height: 900 }
  return {
    panelPresent: true,
    statusAttr: 'loaded',
    blockCount: 1,
    candidates: [
      {
        text: FIXTURE[0],
        rect: { top: 300, bottom: 420, left: 40, right: 900, width: 860, height: 120 },
        viewport,
        style: { display: 'block', visibility: 'visible', opacity: '1' },
        insideSkeleton: false,
        topmost: true,
      },
    ],
    ...overrides,
  }
}

function facts({ scope, chrome, reading: readingFacts, explainer, studyAction, practice = { state: 'not_applicable', reason: null } }) {
  return {
    scope,
    reading: readingFacts ?? { panelPresent: false, statusAttr: null, blockCount: 0, candidates: [] },
    explainer: explainer ?? { state: 'not_applicable', reason: null },
    practice,
    studyAction: studyAction ?? { state: 'not_applicable', reason: null },
    chrome,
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
const analysisScope = { page: 'analysis', view: null }
const workbenchScope = { page: 'workbench', view: 'model' }

const START_ACTIVATION = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 900,
  onStartControl: true,
  onSourceToggle: false,
  onSourceClose: false,
  onViewTab: false,
  onThreadLink: false,
  onNoteBody: false,
  key: null,
}

const SOURCE_ACTIVATION = {
  type: 'pointerdown',
  isTrusted: true,
  atMs: 1100,
  onStartControl: false,
  onSourceToggle: true,
  onSourceClose: false,
  onViewTab: false,
  onThreadLink: false,
  onNoteBody: false,
  key: null,
}

test('a receipt is classified from its status and HTTP status together', () => {
  const created = classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') })
  assert.equal(created.kind, 'created')
  assert.equal(created.consistent, true)
  assert.equal(created.threadId, 'thread-1')
  assert.equal(created.threadRevision, 2)

  const reused = classifyOpenReceipt({ httpStatus: 200, body: receiptBody('reused') })
  assert.equal(reused.kind, 'reused')
  assert.equal(reused.consistent, true)

  const replayed = classifyOpenReceipt({ httpStatus: 200, body: receiptBody('already_applied') })
  assert.equal(replayed.kind, 'replayed')
  assert.equal(replayed.consistent, true)

  // A 201 body served with 200 (or the reverse) is not a classified receipt.
  const inconsistent = classifyOpenReceipt({ httpStatus: 200, body: receiptBody('applied') })
  assert.equal(inconsistent.kind, 'created')
  assert.equal(inconsistent.consistent, false)

  const unknown = classifyOpenReceipt({ httpStatus: 500, body: { status: 'maybe' } })
  assert.equal(unknown.kind, 'unknown')
  assert.equal(unknown.consistent, false)

  assert.equal(classifyOpenReceipt({}).kind, 'unknown')
})

test('identity verification binds the receipt, the read-back and the single unit thread', () => {
  const receipt = classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') })
  const ok = verifyThreadIdentity({
    receipt,
    readBack: readBack(),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1'],
    expectedThreadId: 'thread-1',
  })
  assert.equal(ok.ok, true)
  assert.equal(ok.singleThread, true)
  assert.equal(ok.versionBound, true)

  // A second thread for the same unit is a duplicate archive.
  const duplicate = verifyThreadIdentity({
    receipt,
    readBack: readBack(),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1', 'thread-2'],
  })
  assert.equal(duplicate.ok, false)
  assert.ok(duplicate.problems.includes('duplicate-unit-thread'))

  // A recreated thread is a different thread.
  const mismatched = verifyThreadIdentity({
    receipt,
    readBack: readBack('thread-2'),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-2'],
  })
  assert.ok(mismatched.problems.includes('thread-id-mismatch'))

  // The thread revision moved between receipt and read-back: a version change.
  const bumped = verifyThreadIdentity({
    receipt,
    readBack: readBack('thread-1', 3),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1'],
  })
  assert.ok(bumped.problems.includes('thread-revision-changed'))

  // The material was reprocessed: the frozen source revision no longer matches.
  const changedSource = { ...SOURCE, contentRevisionId: 'rev-8' }
  const changed = verifyThreadIdentity({
    receipt,
    readBack: readBack('thread-1', 2, changedSource),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1'],
  })
  assert.ok(changed.problems.includes('source-version-changed'))
  assert.equal(changed.versionBound, false)

  // Receipt and read-back disagreeing about the frozen version is a change too.
  const split = verifyThreadIdentity({
    receipt: classifyOpenReceipt({
      httpStatus: 201,
      body: receiptBody('applied', 'thread-1', 2, changedSource),
    }),
    readBack: readBack(),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1'],
  })
  assert.ok(split.problems.includes('source-version-changed'))

  // A non-open-unit scenario (resume, note, direct source) has no receipt.
  const noReceipt = verifyThreadIdentity({
    receipt: null,
    readBack: readBack(),
    expectedSource: SOURCE,
    unitThreadIds: ['thread-1'],
    requireReceipt: false,
  })
  assert.equal(noReceipt.ok, true)

  const missing = verifyThreadIdentity({ receipt: null, readBack: readBack(), expectedSource: SOURCE })
  assert.ok(missing.problems.includes('missing-receipt'))
})

test('the note save marker text is mapped, and unknown copy is never saved', () => {
  assert.equal(normalizeSaveStatus('已自动保存'), 'saved')
  assert.equal(normalizeSaveStatus('保存中…'), 'saving')
  assert.equal(normalizeSaveStatus('有未保存更改'), 'dirty')
  assert.equal(normalizeSaveStatus('已从本地恢复未保存草稿'), 'dirty')
  assert.equal(normalizeSaveStatus('未写'), 'empty')
  assert.equal(normalizeSaveStatus('别的文案'), null)
  assert.equal(normalizeSaveStatus(null), null)
})

test('a note is editable only with real typed text in the editor and the read-back', () => {
  const typed = 'lc02-note-8f3a'
  const ok = judgeNoteEdit({
    typedText: typed,
    editorBefore: '',
    editorAfter: typed,
    savedBody: `${typed}\n`,
    revisionBefore: 1,
    revisionAfter: 2,
    saveStatusText: '已自动保存',
  })
  assert.equal(ok.editable, true)
  assert.equal(ok.markerPresentInReadBack, true)

  // Text in the editor but the server read-back does not have it.
  const notPersisted = judgeNoteEdit({
    typedText: typed,
    editorBefore: '',
    editorAfter: typed,
    savedBody: '',
    revisionBefore: 1,
    revisionAfter: 1,
    saveStatusText: '有未保存更改',
  })
  assert.equal(notPersisted.editable, false)
  assert.ok(notPersisted.reasons.includes('not-persisted'))
  assert.ok(notPersisted.reasons.includes('revision-unchanged'))
  assert.ok(notPersisted.reasons.includes('not-saved'))

  // A save status without a real revision is not an edit.
  const noRevision = judgeNoteEdit({
    typedText: typed,
    editorBefore: '',
    editorAfter: typed,
    savedBody: typed,
    revisionBefore: 4,
    revisionAfter: 4,
    saveStatusText: '已自动保存',
  })
  assert.equal(noRevision.editable, false)
  assert.ok(noRevision.reasons.includes('revision-unchanged'))

  // An unchanged editor with the marker already present is not a new edit.
  const unchanged = judgeNoteEdit({
    typedText: typed,
    editorBefore: typed,
    editorAfter: typed,
    savedBody: typed,
    revisionBefore: 2,
    revisionAfter: 2,
    saveStatusText: '已自动保存',
  })
  assert.equal(unchanged.editable, false)
  assert.ok(unchanged.reasons.includes('editor-unchanged'))

  // An empty marker can never pass.
  assert.equal(judgeNoteEdit({}).editable, false)
})

test('resume requires the saved note back and restores a view only when one was saved', () => {
  const marker = 'lc02-resume-91bd'
  const cold = judgeResumeState({
    expectedView: null,
    observedView: 'model',
    expectedThreadId: 'thread-1',
    observedThreadId: 'thread-1',
    marker,
    editorBody: `${marker}\nprevious note`,
  })
  assert.equal(cold.restored, true)
  assert.equal(cold.viewRestored, null, 'no saved view in a cold sample is not a pass or a fail')

  const warm = judgeResumeState({
    expectedView: 'pitfall',
    observedView: 'pitfall',
    expectedThreadId: 'thread-1',
    observedThreadId: 'thread-1',
    marker,
    editorBody: marker,
  })
  assert.equal(warm.restored, true)
  assert.equal(warm.viewRestored, true)

  const lostView = judgeResumeState({
    expectedView: 'pitfall',
    observedView: 'model',
    expectedThreadId: 'thread-1',
    observedThreadId: 'thread-1',
    marker,
    editorBody: marker,
  })
  assert.equal(lostView.restored, false)
  assert.equal(lostView.viewRestored, false)
  assert.ok(lostView.reasons.includes('view-not-restored'))

  const lostNote = judgeResumeState({
    expectedView: null,
    observedView: 'model',
    expectedThreadId: 'thread-1',
    observedThreadId: 'thread-1',
    marker,
    editorBody: '',
  })
  assert.equal(lostNote.restored, false)
  assert.ok(lostNote.reasons.includes('saved-note-not-restored'))

  const wrongThread = judgeResumeState({
    expectedThreadId: 'thread-1',
    observedThreadId: 'thread-2',
    marker,
    editorBody: marker,
  })
  assert.equal(wrongThread.restored, false)
  assert.ok(wrongThread.reasons.includes('thread-route-mismatch'))
})

test('writes are expected only where the scenario intends them', () => {
  const writes = [
    { method: 'POST', path: '/api/study-threads/open-unit' },
    { method: 'PUT', path: '/api/notes/note-1' },
    { method: 'PUT', path: '/api/notes/note-1' },
  ]
  const ok = classifyWrites({ writes, allowOpenUnit: true, requireOpenUnit: true, noteId: 'note-1' })
  assert.equal(ok.problems.length, 0)
  assert.equal(ok.openUnitCount, 1)
  assert.equal(ok.noteSaveCount, 2)

  const openNotAllowed = classifyWrites({
    writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
    noteId: 'note-1',
  })
  assert.ok(openNotAllowed.problems.includes('unexpected-app-write'))

  const secondOpen = classifyWrites({
    writes: [
      { method: 'POST', path: '/api/study-threads/open-unit' },
      { method: 'POST', path: '/api/study-threads/open-unit' },
    ],
    allowOpenUnit: true,
    requireOpenUnit: true,
  })
  assert.ok(secondOpen.problems.includes('duplicate-open-unit-write'))
  assert.equal(secondOpen.duplicateOpenUnit, true)

  const missingOpen = classifyWrites({
    writes: [],
    allowOpenUnit: true,
    requireOpenUnit: true,
  })
  assert.ok(missingOpen.problems.includes('missing-open-unit-write'))

  // A note write to some other note is not this thread's autosave.
  const otherNote = classifyWrites({
    writes: [{ method: 'PUT', path: '/api/notes/note-9' }],
    noteId: 'note-1',
  })
  assert.ok(otherNote.problems.includes('unexpected-app-write'))
})

test('the choice split keeps page load before the press apart from the wait after it', () => {
  const split = choiceTiming({ installedAtMs: 120, activationMs: 900, satisfiedMs: 1300 })
  assert.equal(split.beforeChoiceMs, 780)
  assert.equal(split.afterChoiceMs, 400)

  const missing = choiceTiming({ installedAtMs: 120, activationMs: 900, satisfiedMs: null })
  assert.equal(missing.beforeChoiceMs, 780)
  assert.equal(missing.afterChoiceMs, null)
  assert.equal(missing.afterChoice.mixedClock, false)

  assert.equal(choiceTiming({}).beforeChoiceMs, null)
})

test('a replayed open-unit press is neither a creation nor a reuse', () => {
  // The three receipts from the service must stay distinguishable.
  const kinds = ['applied', 'reused', 'already_applied'].map(
    (status) => classifyOpenReceipt({ httpStatus: status === 'applied' ? 201 : 200, body: receiptBody(status) }).kind,
  )
  assert.deepEqual(kinds, ['created', 'reused', 'replayed'])
})

function firstCreateSnapshot({ satisfied = true } = {}) {
  return {
    installedAt: 100,
    frames: [
      { tMs: 120, facts: facts({ scope: analysisScope, chrome: analysisChrome, studyAction: { state: 'available', reason: null } }) },
      { tMs: 880 },
      {
        tMs: 920,
        facts: facts({
          scope: workbenchScope,
          chrome: { ...workbenchChrome, studyButtonBusy: true },
          explainer: { state: 'blocked', reason: 'no_profile' },
        }),
      },
      {
        tMs: 1050,
        facts: facts({
          scope: workbenchScope,
          chrome: { ...workbenchChrome, studyButtonBusy: false },
          reading: satisfied ? reading() : { panelPresent: true, statusAttr: 'loaded', blockCount: 1, candidates: [] },
          explainer: { state: 'blocked', reason: 'no_profile' },
        }),
      },
      { tMs: 1420 },
    ],
    activations: [START_ACTIVATION, SOURCE_ACTIVATION],
  }
}

test('a satisfied first-create run reports the split and the verified identity', () => {
  const report = buildStartLearningReport({
    scenario: 'first-create',
    temperature: 'cold',
    entry: 'click',
    snapshot: firstCreateSnapshot(),
    expected: FIXTURE,
    deadlineMs: 1420,
    receipt: classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') }),
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    unitThreadIdsBefore: [],
    expectedSource: SOURCE,
    expectedThreadId: null,
    writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.activationToSatisfiedMs, 150)
  assert.equal(report.receipt.kind, 'created')
  assert.equal(report.identity.ok, true)
  assert.equal(report.choiceTiming.beforeChoiceMs, 800)
  assert.equal(report.choiceTiming.afterChoiceMs, 150)
  // No model: the explainer is blocked for its own reason, the reading is available.
  assert.equal(report.capabilities.states.reading.state, 'available')
  assert.equal(report.capabilities.states.explainer.state, 'blocked')
  assert.equal(report.capabilities.states.explainer.reason, 'no_profile')
})

test('a first-create sample with a pre-existing target thread is not a creation', () => {
  const report = buildStartLearningReport({
    scenario: 'first-create',
    temperature: 'cold',
    entry: 'click',
    snapshot: firstCreateSnapshot(),
    expected: FIXTURE,
    deadlineMs: 1420,
    receipt: classifyOpenReceipt({ httpStatus: 200, body: receiptBody('reused') }),
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    unitThreadIdsBefore: ['thread-1'],
    expectedSource: SOURCE,
    writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.ok(report.verificationProblems.includes('target-thread-preexisting'))
  assert.ok(report.verificationProblems.includes('expected-created-receipt'))
})

test('a source version change fails the run even though the body looked readable', () => {
  const report = buildStartLearningReport({
    scenario: 'reopen',
    temperature: 'cold',
    entry: 'click',
    snapshot: firstCreateSnapshot(),
    expected: FIXTURE,
    deadlineMs: 1420,
    receipt: classifyOpenReceipt({ httpStatus: 200, body: receiptBody('reused') }),
    readBack: readBack('thread-1', 2, { ...SOURCE, contentRevisionId: 'rev-8' }),
    unitThreadIds: ['thread-1'],
    unitThreadIdsBefore: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.equal(report.outcome.reason, 'source-version-changed')
  assert.equal(report.identity.versionBound, false)
  // The measured wait is still kept beside the failure, not presented as ready.
  assert.equal(report.activationToSatisfiedMs, 150)
})

test('a delayed auxiliary explainer or an empty body never counts as ready', () => {
  // The fixture body never becomes readable: only the container/title exist and
  // the explainer is blocked. The run must time out, not pass.
  const timedOut = buildStartLearningReport({
    scenario: 'first-create',
    temperature: 'cold',
    entry: 'click',
    snapshot: firstCreateSnapshot({ satisfied: false }),
    expected: FIXTURE,
    deadlineMs: 1420,
    receipt: classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') }),
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    unitThreadIdsBefore: [],
    expectedSource: SOURCE,
    writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
  })
  assert.equal(timedOut.outcome.kind, 'TIMEOUT')
  assert.equal(timedOut.activationToSatisfiedMs, null)
})

test('a duplicate open-unit write fails an otherwise satisfied run', () => {
  const report = buildStartLearningReport({
    scenario: 'reopen',
    temperature: 'cold',
    entry: 'click',
    snapshot: firstCreateSnapshot(),
    expected: FIXTURE,
    deadlineMs: 1420,
    receipt: classifyOpenReceipt({ httpStatus: 200, body: receiptBody('reused') }),
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    unitThreadIdsBefore: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    writes: [
      { method: 'POST', path: '/api/study-threads/open-unit' },
      { method: 'POST', path: '/api/study-threads/open-unit' },
    ],
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.ok(report.verificationProblems.includes('duplicate-open-unit-write'))
})

test('a note-edit run is satisfied only by the persisted read-back and records input-to-saved', () => {
  const typed = 'lc02-note-77aa'
  const snapshot = {
    installedAt: 50,
    frames: [
      { tMs: 100, facts: facts({ scope: workbenchScope, chrome: workbenchChrome, explainer: { state: 'blocked', reason: 'no_profile' } }) },
      { tMs: 1500 },
    ],
    activations: [
      {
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
      },
      {
        type: 'keydown',
        isTrusted: true,
        atMs: 650,
        onStartControl: false,
        onSourceToggle: false,
        onSourceClose: false,
        onViewTab: false,
        onThreadLink: false,
        onNoteBody: true,
        key: 'l',
      },
    ],
  }
  const report = buildStartLearningReport({
    scenario: 'note-edit',
    temperature: 'cold',
    entry: 'direct',
    snapshot,
    expected: FIXTURE,
    deadlineMs: 1700,
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    noteId: 'note-1',
    noteInputAtMs: 650,
    noteSavedAtMs: 1700,
    noteEdit: {
      typedText: typed,
      editorBefore: '',
      editorAfter: typed,
      savedBody: `${typed}\n`,
      revisionBefore: 1,
      revisionAfter: 2,
      saveStatusText: '已自动保存',
    },
    writes: [{ method: 'PUT', path: '/api/notes/note-1' }],
    targetSatisfiedAtMs: 1700,
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.pressKind, 'workbenchView')
  assert.equal(report.press.viewTabId, 'workbench-view-pitfall')
  assert.equal(report.note.editable, true)
  assert.equal(report.noteTimings.inputToSavedMs, 1050)
  assert.equal(report.activationToSatisfiedMs, 1200)
  assert.equal(report.choiceTiming.beforeChoiceMs, 450)
  assert.equal(report.choiceTiming.afterChoiceMs, 1200)
  assert.equal(report.account, null)
})

test('a note edit that never persisted fails the run and is not reported as editable', () => {
  const typed = 'lc02-note-77aa'
  const snapshot = {
    installedAt: 50,
    frames: [{ tMs: 100, facts: facts({ scope: workbenchScope, chrome: workbenchChrome }) }, { tMs: 1500 }],
    activations: [
      {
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
      },
    ],
  }
  const report = buildStartLearningReport({
    scenario: 'note-edit',
    temperature: 'cold',
    entry: 'direct',
    snapshot,
    expected: FIXTURE,
    deadlineMs: 1700,
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    noteId: 'note-1',
    noteEdit: {
      typedText: typed,
      editorBefore: '',
      editorAfter: typed,
      savedBody: '',
      revisionBefore: 1,
      revisionAfter: 1,
      saveStatusText: '有未保存更改',
    },
    writes: [],
    targetSatisfiedAtMs: null,
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.ok(report.verificationProblems.includes('note-not-persisted'))
  assert.equal(report.note.editable, false)
})

test('a resume run restores the saved note and the last view when one was saved', () => {
  const marker = 'lc02-resume-ce01'
  const snapshot = {
    installedAt: 30,
    frames: [
      { tMs: 60, facts: facts({ scope: { page: 'other', view: null }, chrome: { ...analysisChrome, analysisRoute: false } }) },
      { tMs: 900, facts: facts({ scope: workbenchScope, chrome: workbenchChrome, explainer: { state: 'blocked', reason: 'no_profile' } }) },
      { tMs: 1400 },
    ],
    activations: [
      {
        type: 'click',
        isTrusted: true,
        atMs: 700,
        onStartControl: false,
        onSourceToggle: false,
        onSourceClose: false,
        onViewTab: false,
        onThreadLink: true,
        onNoteBody: false,
        key: null,
      },
    ],
  }
  const report = buildStartLearningReport({
    scenario: 'resume',
    temperature: 'warm',
    entry: 'list',
    snapshot,
    expected: FIXTURE,
    deadlineMs: 1500,
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    resumeObserved: {
      view: 'pitfall',
      threadId: 'thread-1',
      editorBody: marker,
    },
    resumeMarker: marker,
    resumeExpectedView: 'pitfall',
    writes: [],
    targetSatisfiedAtMs: 1300,
  })
  assert.equal(report.outcome.kind, 'SATISFIED')
  assert.equal(report.pressKind, 'resumeLink')
  assert.equal(report.resume.restored, true)
  assert.equal(report.resume.viewRestored, true)
  assert.equal(report.activationToSatisfiedMs, 600)
  assert.equal(report.choiceTiming.beforeChoiceMs, 670)
  assert.equal(report.marks.resumeLink.titleMs, 200)
  assert.equal(report.account, null)
})

test('a resume run whose view or note did not come back fails', () => {
  const marker = 'lc02-resume-ce01'
  const snapshot = {
    installedAt: 30,
    frames: [
      { tMs: 900, facts: facts({ scope: workbenchScope, chrome: workbenchChrome }) },
      { tMs: 1400 },
    ],
    activations: [
      {
        type: 'click',
        isTrusted: true,
        atMs: 700,
        onStartControl: false,
        onSourceToggle: false,
        onSourceClose: false,
        onViewTab: false,
        onThreadLink: true,
        onNoteBody: false,
        key: null,
      },
    ],
  }
  const report = buildStartLearningReport({
    scenario: 'resume',
    temperature: 'warm',
    entry: 'list',
    snapshot,
    expected: FIXTURE,
    deadlineMs: 1500,
    readBack: readBack(),
    unitThreadIds: ['thread-1'],
    expectedSource: SOURCE,
    expectedThreadId: 'thread-1',
    resumeObserved: { view: 'model', threadId: 'thread-1', editorBody: '' },
    resumeMarker: marker,
    resumeExpectedView: 'pitfall',
    writes: [],
    targetSatisfiedAtMs: 1300,
  })
  assert.equal(report.outcome.kind, 'FAILED')
  assert.ok(report.verificationProblems.includes('resume-view-not-restored'))
  assert.ok(report.verificationProblems.includes('resume-saved-note-not-restored'))
})

test('a summary keeps cold and warm apart and refuses a claim on any gap', () => {
  const reports = [
    buildStartLearningReport({
      scenario: 'first-create',
      temperature: 'cold',
      entry: 'click',
      snapshot: firstCreateSnapshot(),
      expected: FIXTURE,
      deadlineMs: 1420,
      receipt: classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') }),
      readBack: readBack(),
      unitThreadIds: ['thread-1'],
      unitThreadIdsBefore: [],
      expectedSource: SOURCE,
      writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
    }),
    buildStartLearningReport({
      scenario: 'first-create',
      temperature: 'warm',
      entry: 'click',
      snapshot: firstCreateSnapshot({ satisfied: false }),
      expected: FIXTURE,
      deadlineMs: 1420,
      receipt: classifyOpenReceipt({ httpStatus: 201, body: receiptBody('applied') }),
      readBack: readBack(),
      unitThreadIds: ['thread-1'],
      unitThreadIdsBefore: [],
      expectedSource: SOURCE,
      writes: [{ method: 'POST', path: '/api/study-threads/open-unit' }],
    }),
  ]
  const summary = summariseStartLearning({
    runs: [
      { scenario: 'first-create', temperature: 'cold', run: 1, report: reports[0], path: 'a' },
      { scenario: 'first-create', temperature: 'warm', run: 1, report: reports[1], path: 'b' },
      { scenario: 'reopen', temperature: 'cold', run: 1, report: null, path: 'missing.json' },
    ],
  })
  assert.equal(summary.scenarios['first-create'].cold.runs, 1)
  assert.equal(summary.scenarios['first-create'].cold.byOutcome.SATISFIED, 1)
  assert.equal(summary.scenarios['first-create'].cold.receiptKinds.created, 1)
  assert.equal(summary.scenarios['first-create'].cold.identityOk, 1)
  assert.equal(summary.scenarios['first-create'].warm.byOutcome.TIMEOUT, 1)
  assert.deepEqual(summary.missingRuns, ['missing.json'])
  assert.equal(summary.failures.length, 2)
  assert.equal(summary.performanceClaim, false)
})
