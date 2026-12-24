// The page-side probe for the learning continuity measurement (#1241).
//
// The probe only collects facts; it does not decide anything. `observe.mjs`
// judges those facts in the driver process, so the numbers reported here come
// from the same pure functions the deterministic tests pin. Nothing in this file
// runs under a test harness directly.
//
// Collected per animation frame, on the page's own performance.now() clock:
//
//   reading        is the 原文对照 panel open, what does its body marker say,
//                  and what does each body block render, where, and is it hit
//                  testable at its visible centre
//   explainer      the page's own state markers for 讲解
//   practice       the same for 练习题
//   studyAction    the 资料 page's 开始学习 control
//   chrome         the tab strip and the thread title, recorded so a container
//                  can never be mistaken for a learning action
//
// Frame rows are deduplicated by content: an unchanged frame appends only its
// timestamp, and the driver carries the last full facts forward. The page never
// writes: no fetch, no storage, no navigation, no model call.
//
// `expected` is set by the driver to the synthetic fixture paragraphs this run
// uploaded. It is used by the driver-side judge, not by this probe.

export const PROBE_FILENAME = 'probe.mjs'

export function probeSource() {
  return `(() => {
  const SOURCE_PANEL = '[data-testid="explainer-source-compare"]'
  const BODY_TEXT = '[data-testid="reading-source-text"]'
  const BODY_STATUS = '[data-reading-body-status]'
  const SKELETON = '[data-testid="reading-skeleton"]'
  const START_BUTTON = '[data-testid^="start-unit-study-"]'
  const TAB_STRIP = '[aria-label="学习视图切换"]'
  const EXPLAINER_BODY = '[data-testid="explainer-reading-body"]'
  const EXPLAINER_PREVIEW = '[data-testid="explainer-live-preview"]'
  const EXPLAINER_FRAME = '[data-testid="explainer-frame"]'
  const EXPLAINER_REGENERATING = '[data-testid="explainer-regenerating"]'
  const EXPLAINER_FAILURE = '[data-testid="explainer-failure"]'
  const EXPLAINER_BLOCKED = '[data-testid="explainer-model-blocked"], [data-testid="explainer-model-blocked-local"]'
  const EXPLAINER_CANCEL = '[data-testid="explainer-cancel-generate"], [data-testid="explainer-live-preview-cancel"]'
  const EXPLAINER_STEP_READOUT = '[data-testid="explainer-step-readout"]'
  const NOTE_EDITOR = '#artifact-note-body'
  const TEXT_LIMIT = 4000

  const state = {
    installedAt: performance.now(),
    frames: [],
    activations: [],
    listeners: [],
    windowListeners: [],
    frameMessages: {
      signature: null,
      heightCount: 0,
      heightAtMs: null,
      height: null,
      stateCount: 0,
      stateAtMs: null,
      snapshotCount: 0,
    },
    cancelReason: null,
    probeError: null,
    closed: false,
    lastSignature: null,
  }
  window.__zhifanLearningContinuity = state

  function rectOf(node) {
    const rect = node.getBoundingClientRect()
    return {
      top: rect.top,
      bottom: rect.bottom,
      left: rect.left,
      right: rect.right,
      width: rect.width,
      height: rect.height,
    }
  }

  function effectiveOpacity(node) {
    let opacity = 1
    for (let current = node; current; current = current.parentElement) {
      const value = Number(getComputedStyle(current).opacity)
      if (Number.isFinite(value)) opacity = Math.min(opacity, value)
    }
    return opacity
  }

  function visibleStyle(node) {
    const computed = getComputedStyle(node)
    return {
      display: computed.display,
      visibility: computed.visibility,
      opacity: String(effectiveOpacity(node)),
    }
  }

  // Does the block (or a descendant) own the pixel at the centre of the part of
  // it that is on screen? Anything else means something covers it. null means
  // the page could not answer, which the judge treats as unknown.
  function hitTest(node, rect) {
    const visibleTop = Math.max(rect.top, 0)
    const visibleBottom = Math.min(rect.bottom, window.innerHeight)
    if (visibleBottom <= visibleTop) return null
    const x = Math.min(Math.max(rect.left + rect.width / 2, 1), window.innerWidth - 1)
    const y = visibleTop + (visibleBottom - visibleTop) / 2
    if (x <= 0 || y <= 0 || x >= window.innerWidth || y >= window.innerHeight) return null
    const hit = document.elementFromPoint(x, y)
    if (!hit) return null
    return node === hit || node.contains(hit) || hit.contains(node)
  }

  function styleHides(style) {
    const display = style.display ?? 'block'
    const visibility = style.visibility ?? 'visible'
    const opacity = Number(style.opacity ?? '1')
    if (display === 'none' || visibility === 'hidden' || visibility === 'collapse') return true
    return Number.isFinite(opacity) && opacity < 0.1
  }

  function visibleFacts(node) {
    const rect = rectOf(node)
    return {
      rect,
      viewport: { width: window.innerWidth, height: window.innerHeight },
      style: visibleStyle(node),
      topmost: hitTest(node, rect),
    }
  }

  function sourceSignature(iframe) {
    const text = String(iframe.srcdoc || '')
    let hash = 0
    for (let index = 0; index < text.length; index += 97) {
      hash = ((hash << 5) - hash + text.charCodeAt(index)) | 0
    }
    return text.length + ':' + hash
  }

  function textNodeFacts(node) {
    return String(node && node.textContent ? node.textContent : '').slice(0, TEXT_LIMIT)
  }

  function buttonLabel(button) {
    return String(button && button.textContent ? button.textContent : '')
      .replace(/[\s\u00a0]+/g, ' ')
      .trim()
  }

  function previewFacts() {
    const panel = document.querySelector(EXPLAINER_PREVIEW)
    if (!panel) return { present: false }
    const titleNode = panel.querySelector('[data-testid="explainer-live-preview-title"]')
    const paragraphs = panel.querySelectorAll('p')
    const body = paragraphs.length > 0 ? paragraphs[paragraphs.length - 1] : panel
    return {
      present: true,
      title: textNodeFacts(titleNode).slice(0, 200),
      text: textNodeFacts(body),
      ...visibleFacts(body),
    }
  }

  function explainerBodyFacts() {
    const node = document.querySelector(EXPLAINER_BODY)
    if (!node) return { present: false }
    const titleNode = node.querySelector('h3')
    return {
      present: true,
      title: textNodeFacts(titleNode).slice(0, 200),
      text: textNodeFacts(node),
      ...visibleFacts(node),
    }
  }

  function explainerInteractiveFacts() {
    const frame = document.querySelector(EXPLAINER_FRAME)
    const stepNode = document.querySelector(EXPLAINER_STEP_READOUT)
    const stepReadout = stepNode ? textNodeFacts(stepNode).slice(0, 300) : null
    if (!frame) {
      return {
        present: false,
        visible: false,
        documentPresent: false,
        heightMessageAtMs: null,
        stateMessageAtMs: null,
        heightMessageCount: 0,
        stateMessageCount: 0,
        stepReadout,
      }
    }
    const srcdoc = String(frame.srcdoc || '')
    const signature = sourceSignature(frame)
    const messages = state.frameMessages
    const matches = messages.signature !== null && messages.signature === signature
    return {
      present: true,
      ...visibleFacts(frame),
      documentPresent: srcdoc.length > 0,
      srcdocLength: srcdoc.length,
      heightMessageAtMs: matches ? messages.heightAtMs : null,
      stateMessageAtMs: matches ? messages.stateAtMs : null,
      heightMessageCount: matches ? messages.heightCount : 0,
      stateMessageCount: matches ? messages.stateCount : 0,
      stepReadout,
    }
  }

  function explainerGenerationFacts(scope) {
    const buttons = Array.from(document.querySelectorAll('button'))
    const findExact = (label) => buttons.find((button) => buttonLabel(button) === label) || null
    const generatingButton = buttons.find((button) =>
      /^正在生成讲解/.test(buttonLabel(button)) || /^正在重新生成/.test(buttonLabel(button))
    )
    const control = (button) =>
      button
        ? {
            present: true,
            disabled:
              button.hasAttribute('disabled') || button.getAttribute('aria-disabled') === 'true',
          }
        : { present: false, disabled: false }
    const regenerating = document.querySelector(EXPLAINER_REGENERATING) !== null
    const cancelNode = document.querySelector(EXPLAINER_CANCEL)
    const failureNode = document.querySelector(EXPLAINER_FAILURE)
    let failure = { present: false, kind: null, reason: null, text: null }
    if (failureNode) {
      const guidance = failureNode.querySelector('[data-model-reason]')
      failure = {
        present: true,
        kind: failureNode.getAttribute('data-failure-kind') || null,
        reason: guidance ? guidance.getAttribute('data-model-reason') : null,
        text: textNodeFacts(failureNode).slice(0, 500),
      }
    }
    const blockedNode = document.querySelector(EXPLAINER_BLOCKED)
    let blocked = { present: false, reason: null }
    if (blockedNode) {
      const marker =
        document.querySelector(
          '[data-testid="explainer-model-blocked"] [data-model-reason], [data-testid="explainer-model-blocked"][data-model-reason], [data-testid="explainer-model-blocked-local"][data-model-reason]'
        ) || blockedNode
      blocked = {
        present: true,
        reason: marker.getAttribute('data-model-reason') || null,
      }
    }
    const modelLoading = document.querySelector('[data-testid="explainer-model-loading"]') !== null
    const body = explainerBodyFacts()
    return {
      generating: regenerating || Boolean(cancelNode) || Boolean(generatingButton),
      regenerating,
      cancelPresent: Boolean(cancelNode),
      generatingButton: Boolean(generatingButton),
      busyButton: Boolean(generatingButton && control(generatingButton).disabled),
      modelLoading,
      controls: {
        generate: control(findExact('生成本节讲解')),
        regenerate: control(findExact('重新生成')),
        forceInteractive: control(findExact('转为可交互演示')),
        retry: control(findExact('重试生成')),
      },
      failure,
      blocked,
      empty: !body.present && !failure.present && !blocked.present && scope.page === 'workbench',
      preview: previewFacts(),
      body,
      interactive: explainerInteractiveFacts(),
    }
  }

  function noteEditingFacts(scope) {
    if (scope.page !== 'workbench') return { state: 'unobserved', reason: null }
    if (scope.view !== 'pitfall') return { state: 'not_applicable', reason: null }
    const editor = document.querySelector(NOTE_EDITOR)
    if (!editor) return { state: 'unobserved', reason: null }
    const disabled =
      editor.hasAttribute('disabled') || editor.getAttribute('aria-disabled') === 'true'
    const placement = visibleFacts(editor)
    if (disabled) return { state: 'blocked', reason: 'editor-disabled' }
    if (styleHides(placement.style)) return { state: 'blocked', reason: 'editor-hidden' }
    if (placement.topmost === false) return { state: 'blocked', reason: 'editor-occluded' }
    if (placement.topmost !== true) return { state: 'unknown', reason: 'editor-occlusion-unknown' }
    const rect = placement.rect
    const viewport = placement.viewport
    if (!(rect.width > 1) || !(rect.height > 1)) {
      return { state: 'blocked', reason: 'editor-zero-size' }
    }
    if (rect.right < 0 || rect.left > viewport.width || rect.bottom < 0 || rect.top > viewport.height) {
      return { state: 'blocked', reason: 'editor-offscreen' }
    }
    return { state: 'available', reason: null }
  }

  function readingFacts() {
    const panel = document.querySelector(SOURCE_PANEL)
    if (!panel) {
      return { panelPresent: false, statusAttr: null, blockCount: 0, candidates: [] }
    }
    const body = panel.querySelector(BODY_STATUS)
    const viewport = { width: window.innerWidth, height: window.innerHeight }
    const candidates = []
    for (const node of panel.querySelectorAll(BODY_TEXT)) {
      const rect = rectOf(node)
      candidates.push({
        text: String(node.textContent || '').slice(0, TEXT_LIMIT),
        rect,
        viewport,
        style: visibleStyle(node),
        insideSkeleton: Boolean(node.closest(SKELETON)),
        topmost: hitTest(node, rect),
      })
    }
    return {
      panelPresent: true,
      statusAttr: body ? body.getAttribute('data-reading-body-status') : null,
      blockCount: body ? Number(body.getAttribute('data-reading-block-count') || '0') : 0,
      skeletonPresent: Boolean(panel.querySelector(SKELETON)),
      candidates,
    }
  }

  // A capability's own state markers decide it. Available means a usable
  // control is there; blocked means the page is showing that this cannot run and
  // why; unobserved means this run never saw either.
  // Reason prose lives on a descendant (ModelGuidance carries data-model-reason),
  // so read the blocker's own attribute first and then the descendant marker.
  function reasonOf(blocker, reasonAttributes) {
    const marker = blocker.querySelector('[data-model-reason]')
    const reason = marker ? marker.getAttribute('data-model-reason') : null
    if (reason) return reason
    for (const name of reasonAttributes) {
      const own = blocker.getAttribute(name)
      if (own) return own
    }
    return null
  }

  function actionFacts(controlSelector, blockerSelector, reasonAttributes, applicable) {
    if (!applicable) return { state: 'not_applicable', reason: null, busy: false }
    const blocker = document.querySelector(blockerSelector)
    if (blocker) {
      return { state: 'blocked', reason: reasonOf(blocker, reasonAttributes) || 'blocked', busy: false }
    }
    const control = document.querySelector(controlSelector)
    if (!control) return { state: 'unobserved', reason: null, busy: false }
    const disabled =
      control.hasAttribute('disabled') || control.getAttribute('aria-disabled') === 'true'
    return {
      state: disabled ? 'blocked' : 'available',
      reason: disabled ? 'control-disabled' : null,
      busy: disabled,
    }
  }

  // Which capabilities this step can actually look at. The analysis page's
  // 开始学习 control is only there before the workbench loads, and the practice
  // view is not open on the default view, so claiming either was decided would
  // be a false observation. They are not_applicable here and stay in the
  // measurement boundary.
  function pageScope() {
    const body = document.querySelector('[data-testid="workbench-view-body"]')
    if (body) return { page: 'workbench', view: body.getAttribute('data-view') || null }
    if (document.querySelector(START_BUTTON)) return { page: 'analysis', view: null }
    return { page: 'other', view: null }
  }

  function facts() {
    const scope = pageScope()
    const onWorkbench = scope.page === 'workbench'
    const onAnalysis = scope.page === 'analysis'
    return {
      scope,
      reading: onWorkbench || onAnalysis ? readingFacts() : readingFacts(),
      explainer: actionFacts(
        '[data-testid="explainer-reading-body"]',
        '[data-testid="explainer-model-blocked"], [data-testid="explainer-failure"]',
        ['data-model-reason', 'data-failure-kind'],
        onWorkbench,
      ),
      practice: actionFacts(
        '[data-testid="practice-pack-body"], [data-testid="practice-active-item"]',
        '[data-testid="practice-model-blocked"], [data-testid="practice-failure"], [data-testid="practice-source-invalid"]',
        ['data-model-reason'],
        onWorkbench && scope.view === 'quiz',
      ),
      studyAction: actionFacts(START_BUTTON, '[data-testid="learn-here-error"]', [], onAnalysis),
      noteEditing: noteEditingFacts(scope),
      generation: explainerGenerationFacts(scope),
      // Recorded so a container can never be reported as a usable workbench.
      chrome: {
        tabStrip: document.querySelector(TAB_STRIP) !== null,
        title:
          document.querySelector('h1[data-testid="workbench-title"], h1[data-thread-revision]') !== null,
        workbenchBody: document.querySelector('[data-testid="workbench-view-body"]') !== null,
        threadRoute: /^\\/threads\\/[^/]+/.test(window.location.pathname),
        analysisRoute: /^\\/analysis\\//.test(window.location.pathname),
        studyButtonBusy: (() => {
          const button = document.querySelector(START_BUTTON)
          if (!button) return false
          return (
            button.hasAttribute('disabled') ||
            button.getAttribute('aria-disabled') === 'true' ||
            /正在/.test(String(button.textContent || ''))
          )
        })(),
      },
    }
  }

  function tick() {
    if (state.closed) return
    try {
      const current = facts()
      const signature = JSON.stringify(current)
      if (signature === state.lastSignature) {
        state.frames.push({ tMs: performance.now() })
      } else {
        state.lastSignature = signature
        state.frames.push({ tMs: performance.now(), facts: current })
      }
    } catch (error) {
      state.probeError = String(error && error.message ? error.message : error)
    }
    if (!state.closed) requestAnimationFrame(tick)
  }

  // The 原文对照 toggle has no test id, so it is recognised by its own visible
  // label through the button it sits in. Matching a label is a test seam, not a
  // product fact: if the label changes, this reports no toggle press instead of
  // inventing one.
  function toggleLabel(target) {
    if (!target || typeof target.closest !== 'function') return ''
    const button = target.closest('button')
    return button ? String(button.textContent || '') : ''
  }

  function noteFrameMessage(event) {
    const frame = document.querySelector(EXPLAINER_FRAME)
    if (!frame || !event.source || event.source !== frame.contentWindow) return
    const data = event.data
    if (!data || typeof data !== 'object') return
    const atMs = performance.now()
    if (data.type === 'zhifan:explainer-height') {
      const height = Number(data.height)
      if (Number.isFinite(height) && height > 0) {
        state.frameMessages.heightCount += 1
        state.frameMessages.heightAtMs = atMs
        state.frameMessages.height = height
        state.frameMessages.signature = sourceSignature(frame)
      }
      return
    }
    if (data.type === 'zhifan:explainer:state') {
      state.frameMessages.stateCount += 1
      state.frameMessages.stateAtMs = atMs
      state.frameMessages.signature = sourceSignature(frame)
      return
    }
    if (data.type === 'zhifan:explainer:snapshot') {
      state.frameMessages.snapshotCount += 1
    }
  }
  window.addEventListener('message', noteFrameMessage)
  state.windowListeners.push(['message', noteFrameMessage])

  const record = (type) => (event) => {
    const target = event.target
    const onStart = target && target.closest ? target.closest(START_BUTTON) : null
    const targetButton = target && target.closest ? target.closest('button') : null
    const label = buttonLabel(targetButton)
    const viewTab = target && target.closest ? target.closest('[role="tab"]') : null
    const anchor = target && target.closest ? target.closest('a[href]') : null
    const href = anchor ? String(anchor.getAttribute('href') || '') : ''
    const viewTabAttr = targetButton ? targetButton.getAttribute('data-testid') : null
    const generateAction =
      label === '生成本节讲解'
        ? 'generate'
        : label === '重新生成'
          ? 'regenerate'
          : label === '转为可交互演示'
            ? 'force-interactive'
            : label === '重试生成' || label === '重新生成演示'
              ? 'retry'
              : null
    state.activations.push({
      type,
      isTrusted: event.isTrusted === true,
      atMs: performance.now(),
      onStartControl: Boolean(onStart),
      onGenerateControl: generateAction !== null,
      generateAction,
      onCancelGenerate:
        Boolean(targetButton &&
          (targetButton.matches(EXPLAINER_CANCEL) ||
            label === '取消生成' ||
            (label === '取消' && Boolean(targetButton.closest('[data-testid="explainer-live-preview"]'))))),
      onReopenExplainer: viewTabAttr === 'workbench-view-model',
      viewTab: viewTabAttr && viewTabAttr.startsWith('workbench-view-')
        ? viewTabAttr.slice('workbench-view-'.length)
        : null,
      // 原文对照 opens the panel, 收起原文对照 closes it: distinct presses.
      onSourceToggle: (() => {
        const labelText = toggleLabel(target)
        return /原文对照/.test(labelText) && !/收起/.test(labelText)
      })(),
      onSourceClose: /收起原文对照/.test(toggleLabel(target)),
      onViewTab: Boolean(viewTab),
      viewTabId: viewTab ? viewTab.getAttribute('data-testid') : null,
      onThreadLink: /^\\/threads\\/[^/?#]+$/.test(href),
      onNoteBody: Boolean(target && target.closest && target.closest('#artifact-note-body')),
      key: type === 'keydown' ? event.key : null,
    })
  }

  for (const type of ['pointerdown', 'click', 'keydown']) {
    const listener = record(type)
    document.addEventListener(type, listener, true)
    state.listeners.push([type, listener])
  }

  window.__zhifanLearningContinuityCancel = (reason) => {
    state.cancelReason = String(reason || 'cancelled')
  }
  window.__zhifanLearningContinuityStop = () => {
    state.closed = true
    state.stoppedAtMs = performance.now()
    for (const [type, listener] of state.listeners) {
      document.removeEventListener(type, listener, true)
    }
    for (const [type, listener] of state.windowListeners) {
      window.removeEventListener(type, listener)
    }
  }
  window.__zhifanLearningContinuitySnapshot = () => ({
    installedAt: state.installedAt,
    stoppedAtMs: state.stoppedAtMs || null,
    frames: state.frames,
    activations: state.activations,
    cancelReason: state.cancelReason,
    probeError: state.probeError,
  })
  requestAnimationFrame(tick)
  return true
})()`
}
