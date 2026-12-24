// What counts as the source body being readable (#1241).
//
// The judgement is not "some prose is on screen". It is:
//
//   the 原文对照 panel is open, and inside it one reading block of the correct
//   unit renders the fixture text this run already knows, styled visible, fully
//   inside the viewport on both axes, and not covered by anything else.
//
// That is why there is no length threshold and no blacklist of empty-state
// wording here: a summary, a heading, a badge or a placeholder cannot pass
// unless it reproduces the known body text inside the source panel, and a real
// short sentence still passes. The known text comes from the same synthetic
// fixture the run uploads, never from the product.
//
// A usable workbench is a separate question: at least one meaningful learning
// action is executable now. A title, a container, an empty state or a clickable
// tab strip is not an action; an undecidable read is "unknown", never
// "available"; a capability the run never looked at is "unobserved".

export const SOURCE_PANEL_TESTID = 'explainer-source-compare'
export const BODY_TEXT_TESTID = 'reading-source-text'

const VALID_ACTION_STATES = new Set([
  'available',
  'blocked',
  'unknown',
  'unobserved',
  'not_applicable',
])

// Learning actions this journey can observe. `capability` names what each one
// depends on, so a model outage is never reported as a missing source.
export const ACTIONS = [
  { name: 'reading', capability: 'source_reading', label: '原文正文可读' },
  { name: 'explainer', capability: 'explainer_generation', label: '讲解可读或可生成' },
  { name: 'practice', capability: 'practice_generation', label: '练习题可作答' },
  { name: 'studyAction', capability: 'study_action', label: '资料页单元学习动作' },
]

const ACTION_BY_NAME = new Map(ACTIONS.map((action) => [action.name, action]))

// Matching ignores whitespace entirely: the rendered body re-wraps lines and
// collapses spaces, and a CJK sentence gains or loses a space depending on how
// the browser breaks the line. Removing it compares the characters that matter.
export function normaliseBodyText(text) {
  return String(text ?? '').replace(/[\s\u00a0]+/g, '')
}

// Horizontal containment is exact: a block clipped by the viewport edge is not
// fully readable. Vertical containment allows a block taller than the viewport
// to be read by scrolling, and then asks for at least half of it on screen.
function insideViewport(rect, viewport) {
  if (!rect || !viewport) return false
  const width = rect.width ?? rect.right - rect.left
  const height = rect.height ?? rect.bottom - rect.top
  if (!(width > 1) || !(height > 1)) return false
  if (rect.left < -1 || rect.right > viewport.width + 1) return false
  const visibleTop = Math.max(rect.top, 0)
  const visibleBottom = Math.min(rect.bottom, viewport.height)
  const visibleHeight = visibleBottom - visibleTop
  if (visibleHeight <= 0) return false
  if (height <= viewport.height) return visibleHeight >= height - 1
  return visibleHeight >= height * 0.5
}

function styleHides(style = {}) {
  const display = style.display ?? 'block'
  const visibility = style.visibility ?? 'visible'
  const opacity = Number(style.opacity ?? '1')
  if (display === 'none' || visibility === 'hidden' || visibility === 'collapse') return true
  return Number.isFinite(opacity) && opacity < 0.1
}

// Shared visibility judgement for an element a run claims a learner can see.
// The source body, the explainer preview, the published body and the
// interactive frame all reuse this so a hidden or clipped element can never
// pass as readable just because its text is in the DOM.
export function isVisiblePlacement({ rect, viewport, style, topmost } = {}) {
  if (styleHides(style)) return { visible: false, reason: 'hidden-style' }
  if (!insideViewport(rect, viewport)) {
    return { visible: false, reason: 'not-fully-in-viewport' }
  }
  if (topmost === false) return { visible: false, reason: 'occluded' }
  if (topmost !== true) return { visible: false, reason: 'occlusion-unknown' }
  return { visible: true, reason: 'visible' }
}

// One collected candidate: a `pre[data-testid="reading-source-text"]` block
// rendered in the source panel, plus the facts the browser reported for it.
//  `expected`       the fixture paragraphs this run uploaded
//  `topmost`        document.elementFromPoint at the visible centre hit the
//                   block or a descendant (true), something else (false), or the
//                   page could not answer (null)
export function evaluateSourceCandidate({
  text,
  rect,
  viewport,
  style,
  insideSkeleton,
  topmost,
  expected = [],
} = {}) {
  if (insideSkeleton) return { readable: false, reason: 'inside-skeleton' }
  if (styleHides(style)) return { readable: false, reason: 'hidden-style' }
  if (!insideViewport(rect, viewport)) return { readable: false, reason: 'not-fully-in-viewport' }
  if (topmost === false) return { readable: false, reason: 'occluded' }
  if (topmost !== true) return { readable: false, reason: 'occlusion-unknown' }

  const body = normaliseBodyText(text)
  const match = expected.map(normaliseBodyText).find((item) => item && body.includes(item))
  if (!match) return { readable: false, reason: 'expected-text-absent' }
  return { readable: true, reason: 'readable', matchedText: match }
}

// `statusAttr` is the reading component's `data-reading-body-status`. It is a
// state marker, so "loading" fails before any candidate is judged.
export function describeSourceBody({
  panelPresent = false,
  statusAttr = null,
  blockCount = 0,
  candidates = [],
  expected = [],
} = {}) {
  const base = {
    readable: false,
    panelPresent,
    statusAttr,
    blockCount,
    candidates: candidates.length,
    matchedText: null,
    candidateReasons: [],
  }
  if (!panelPresent) return { ...base, reason: 'source-panel-absent' }
  if (statusAttr === 'loading') return { ...base, reason: 'body-status-loading' }
  if (candidates.length === 0) return { ...base, reason: 'no-body-block' }

  const reasons = []
  for (const candidate of candidates) {
    const result = evaluateSourceCandidate({ ...candidate, expected })
    if (result.readable) {
      return { ...base, readable: true, reason: 'readable', matchedText: result.matchedText }
    }
    reasons.push(result.reason)
  }
  // Report the reason that explains the failure best: the fixture text being
  // missing is a different defect from the block being covered or clipped.
  const order = [
    'expected-text-absent',
    'not-fully-in-viewport',
    'occluded',
    'occlusion-unknown',
    'hidden-style',
    'inside-skeleton',
  ]
  const reason = order.find((item) => reasons.includes(item)) ?? reasons[0] ?? 'not-readable'
  return { ...base, reason, candidateReasons: reasons }
}

function normaliseAction(name, value, reading) {
  const capability = ACTION_BY_NAME.get(name).capability
  if (name === 'reading') {
    if (!reading) return { name, capability, state: 'not_applicable', reason: null }
    if (reading.readable === undefined) {
      return { name, capability, state: 'unobserved', reason: null }
    }
    return {
      name,
      capability,
      state: reading.readable ? 'available' : 'blocked',
      reason: reading.reason ?? null,
    }
  }
  if (!value) return { name, capability, state: 'unobserved', reason: null }
  return {
    name,
    capability,
    state: VALID_ACTION_STATES.has(value.state) ? value.state : 'unobserved',
    reason: value.reason ?? null,
  }
}

// `reading` is a describeSourceBody() result; the other three are
// { state, reason } as the page observed them.
export function describeLearningAction({ reading, explainer, practice, studyAction } = {}) {
  const input = { explainer, practice, studyAction }
  const actions = {}
  for (const spec of ACTIONS) {
    actions[spec.name] = normaliseAction(spec.name, input[spec.name], reading)
  }
  const names = ACTIONS.map((action) => action.name)
  const pick = (state) => names.filter((name) => actions[name].state === state)

  const availableActions = pick('available')
  const unknownActions = pick('unknown')
  const unobservedActions = pick('unobserved')
  const blockedActions = pick('blocked')
  const notApplicableActions = pick('not_applicable')

  // A journey without an attached source (a free topic) has no source body to
  // read. That is not a defect and not an available action either, so it is
  // reported apart and never decides the workbench state.
  const decisive = names.filter((name) => actions[name].state !== 'not_applicable')
  let state
  if (decisive.some((name) => actions[name].state === 'available')) state = 'available'
  else if (
    decisive.length === 0 ||
    decisive.some(
      (name) => actions[name].state === 'unknown' || actions[name].state === 'unobserved',
    )
  ) {
    state = 'unknown'
  } else state = 'blocked'

  return {
    state,
    available: state === 'available',
    availableActions,
    blockedActions,
    unknownActions,
    unobservedActions,
    notApplicableActions,
    actions,
    // The measurement boundary: which capabilities this run decided, and which
    // it left unknown or never looked at.
    decidedCapabilities: ACTIONS.filter(
      (spec) => actions[spec.name].state === 'available' || actions[spec.name].state === 'blocked',
    ).map((spec) => spec.capability),
    undecidedCapabilities: ACTIONS.filter(
      (spec) =>
        actions[spec.name].state === 'unknown' ||
        actions[spec.name].state === 'unobserved' ||
        actions[spec.name].state === 'not_applicable',
    ).map((spec) => spec.capability),
  }
}
