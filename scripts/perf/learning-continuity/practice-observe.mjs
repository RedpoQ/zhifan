// What the practice-pack stages mean in the observation (#1244).
//
// Three facts are kept apart on purpose:
//
//   preview     one complete question of a half-written reply, visible and
//               thinkable but read-only: it has no answer controls and no
//               formal identity, so it can never be submitted;
//   inputtable  the formal pack's own answer control accepts input (an option
//               button or an editable text field);
//   formally    the formal pack's own submit action is usable now (a choice
//   answerable  click that submits, or the submit button enabled after a real
//               pick/text).
//
// The positive evidence for "formally answerable" is the formal pack body and
// its own control, never the preview block. Answer text is checked separately:
// the scene judge reports any forbidden answer/explanation text it saw, and
// replay allows it only at or after the submission receipt frame.
import { normaliseBodyText } from './observe.mjs'

export const PRACTICE_STAGES = [
  'click',
  'thinkable',
  'inputtable',
  'formallyAnswerable',
  'submitReceipt',
  'readback',
]

const CHOICE_KINDS = new Set(['true_false', 'single_choice', 'multiple_choice'])

function styleHides(style = {}) {
  const display = style.display ?? 'block'
  const visibility = style.visibility ?? 'visible'
  const opacity = Number(style.opacity ?? '1')
  if (display === 'none' || visibility === 'hidden' || visibility === 'collapse') return true
  return Number.isFinite(opacity) && opacity < 0.1
}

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

function optionLabel(option) {
  if (typeof option === 'string') return option
  if (!option || typeof option !== 'object') return ''
  return String(option.label ?? option.text ?? '')
}

function optionKey(option, index) {
  if (!option || typeof option !== 'object') return `option-${index}`
  return String(option.key ?? option.testid ?? `option-${index}`)
}

export function findForbiddenTexts(text, forbiddenTexts = []) {
  const haystack = normaliseBodyText(text)
  if (!haystack) return []
  const found = []
  for (const item of forbiddenTexts) {
    const needle = normaliseBodyText(item)
    if (!needle) continue
    if (haystack.includes(needle) && !found.includes(item)) found.push(item)
  }
  return found
}

function previewVisibility(preview) {
  if (!preview || preview.present !== true) return { visible: false, reason: 'preview-absent' }
  if (styleHides(preview.style)) return { visible: false, reason: 'preview-hidden' }
  if (!insideViewport(preview.rect, preview.viewport)) {
    return { visible: false, reason: 'preview-not-fully-in-viewport' }
  }
  if (preview.topmost === false) return { visible: false, reason: 'preview-occluded' }
  if (preview.topmost !== true) return { visible: false, reason: 'preview-occlusion-unknown' }
  return { visible: true, reason: null }
}

// `preview` is the probe's preview block facts.
export function describePracticePreview(preview = {}, { forbiddenTexts = [] } = {}) {
  const base = {
    present: preview.present === true,
    thinkable: false,
    answerable: false,
    inputtable: false,
    formallyAnswerable: false,
    reason: null,
    leaks: [],
    prompt: '',
    kind: preview.kind ?? null,
    optionLabels: [],
    optionCount: 0,
    controlCount: Number(preview.controlCount ?? 0),
    identityPresent: preview.identityPresent === true,
  }
  if (!base.present) return { ...base, reason: 'preview-absent' }

  const visibility = previewVisibility(preview)
  if (!visibility.visible) return { ...base, reason: visibility.reason }

  const options = Array.isArray(preview.options) ? preview.options : []
  const labels = options.map(optionLabel).map((item) => item.trim()).filter(Boolean)
  const prompt = String(preview.prompt ?? '').trim()
  const text =
    String(preview.text ?? '') ||
    [prompt, ...labels].filter(Boolean).join(' ')
  const leaks = findForbiddenTexts(text, forbiddenTexts)

  const common = {
    ...base,
    prompt,
    optionLabels: labels,
    optionCount: labels.length,
    leaks,
  }

  if (base.controlCount > 0) return { ...common, reason: 'preview-has-controls' }
  if (base.identityPresent) return { ...common, reason: 'preview-has-identity' }
  if (!prompt) return { ...common, reason: 'preview-incomplete' }
  // A short-answer preview has no options; a choice preview needs at least two
  // distinct labels. One lone option is a half-written item, not a question.
  if (labels.length === 1 || new Set(labels).size !== labels.length) {
    return { ...common, reason: 'preview-incomplete' }
  }
  if (labels.length > 0 && labels.length < 2) {
    return { ...common, reason: 'preview-incomplete' }
  }
  return { ...common, thinkable: true, reason: 'preview-readable' }
}

function defaultFormal() {
  return {
    packBodyPresent: false,
    activeItemPresent: false,
    kindHint: null,
    promptText: '',
    options: [],
    textarea: null,
    submit: { present: false, enabled: false, label: '' },
    verdict: {
      present: false,
      tone: null,
      text: '',
      pendingJudgement: false,
      notJudged: false,
      reviewReceipt: false,
    },
    hint: { shown: false, expanded: false },
    failure: { present: false, kind: null, text: '', modelReason: null, retryAvailable: false },
    submitFailure: { present: false, text: '', modelReason: null },
    cancel: { available: false, requested: false, failed: false, failureText: '' },
    modelBlocked: { present: false, reason: null },
  }
}

export function evaluatePracticeScene(scene = {}, { forbiddenTexts = [] } = {}) {
  const formalInput = scene.formal ?? {}
  const formal = { ...defaultFormal(), ...formalInput }
  const preview = describePracticePreview(scene.preview ?? {}, { forbiddenTexts })

  const options = Array.isArray(formal.options) ? formal.options : []
  const enabledOptions = options.filter((option) => option && option.disabled !== true)
  const textarea = formal.textarea && formal.textarea.present ? formal.textarea : null
  const textareaEditable = Boolean(
    textarea && textarea.readOnly !== true && textarea.disabled !== true,
  )
  const submit = formal.submit ?? { present: false, enabled: false, label: '' }
  const submitEnabled =
    submit.present === true &&
    submit.enabled === true &&
    !/正在提交/.test(String(submit.label ?? ''))

  const modelBlocked = Boolean(
    formal.modelBlocked?.present === true ||
      (formal.failure?.present === true &&
        (formal.failure.kind === 'model' || formal.failure.modelReason)),
  )
  const modelReason = formal.modelBlocked?.reason ?? formal.failure?.modelReason ?? null
  const failurePresent = formal.failure?.present === true
  const generationFailed = failurePresent && !modelBlocked
  const failureText = failurePresent ? String(formal.failure.text ?? '') || null : null
  const generating = Boolean(scene.generating === true || scene.regenerating === true)
  const receiptPresent = formal.verdict?.present === true
  const receiptTone = receiptPresent ? formal.verdict?.tone ?? null : null
  const hintShown = Boolean(formal.hint?.shown === true || formal.hint?.expanded === true)
  const cancelRequested = Boolean(scene.cancelRequested === true || formal.cancel?.requested === true)

  const promptText = String(formal.promptText ?? '').trim()
  const formalPresent = Boolean(
    formal.packBodyPresent === true && formal.activeItemPresent === true && promptText,
  )

  let answerMode = null
  if (textarea) answerMode = 'short_answer'
  else if (CHOICE_KINDS.has(formal.kindHint)) answerMode = formal.kindHint
  else if (options.length > 0) answerMode = formal.kindHint ?? 'choice'

  const selectedKeys = options
    .filter((option) => option && option.pressed === true)
    .map((option, index) => optionKey(option, index))

  let inputtable = false
  if (formalPresent) {
    if (answerMode === 'short_answer') inputtable = textareaEditable
    else if (options.length > 0) inputtable = enabledOptions.length > 0
  }

  let formallyAnswerable = false
  if (formalPresent && !receiptPresent) {
    if (answerMode === 'short_answer') {
      formallyAnswerable = textareaEditable && submitEnabled
    } else if (answerMode === 'multiple_choice') {
      formallyAnswerable = enabledOptions.length > 0 && submitEnabled
    } else if (answerMode === 'single_choice' || answerMode === 'true_false') {
      formallyAnswerable = enabledOptions.length > 0
    }
  }

  const thinkable = preview.thinkable || formalPresent
  const thinkableSource = preview.thinkable ? 'preview' : formalPresent ? 'formal' : null

  let reason = null
  if (modelBlocked) reason = `model-blocked:${modelReason || 'unknown'}`
  else if (generationFailed) reason = 'practice-failure'
  else if (formallyAnswerable) reason = null
  else if (receiptPresent) reason = 'practice-answered'
  else if (preview.thinkable && !formalPresent) reason = 'practice-preview-readonly'
  else if (generating) {
    reason = formalPresent && !inputtable ? 'practice-regenerating-readonly' : 'practice-generating'
  } else if (formalPresent && !inputtable) reason = 'practice-question-not-inputtable'
  else if (inputtable && !formallyAnswerable) reason = 'practice-awaiting-answer-input'
  else if (!formalPresent && scene.view !== 'quiz') reason = 'quiz-view-not-open'
  else if (!formalPresent && scene.panePresent !== true) reason = 'practice-pane-absent'

  const learningAction =
    formalPresent && (inputtable || formallyAnswerable || receiptPresent)
      ? 'available'
      : modelBlocked || generationFailed || generating || preview.present || formalPresent
        ? 'blocked'
        : 'unknown'

  const answerLeaks = [
    ...preview.leaks,
    ...findForbiddenTexts(scene.text ?? '', forbiddenTexts),
  ]

  return {
    preview,
    formalPresent,
    thinkable,
    thinkableSource,
    inputtable,
    formallyAnswerable,
    answerMode,
    selectedKeys,
    textItemId: textarea?.itemId ?? null,
    hintShown,
    generating,
    receiptPresent,
    receiptTone,
    modelBlocked,
    modelReason,
    generationFailed,
    failureText,
    cancelRequested,
    submitFailurePresent: formal.submitFailure?.present === true,
    submitFailureText: String(formal.submitFailure?.text ?? '') || null,
    submitFailureModelReason: formal.submitFailure?.modelReason ?? null,
    cancelFailureText: formal.cancel?.failureText ? String(formal.cancel.failureText) : null,
    answerLeaks,
    learningAction,
    reason,
  }
}
