// The page-side probe for the workbench state-switching baseline (#1245).
//
// The probe only collects facts; it does not decide anything. `restore.mjs`
// judges those facts in the driver process, so every restore number comes from
// the same pure functions the deterministic tests pin. Nothing in this file
// writes: no fetch, no storage setter, no navigation, no model call.
//
// Collected per animation frame, on the page's own performance.now() clock:
//
//   scope        route, thread id and the thread header revision
//   view         the active workbench view and the tab strip
//   source       the 原文对照 panel: open, body status, scrollTop and the
//                paragraph block at the top of the visible viewport
//   explainer    the 讲解 surface state and its blocked reason
//   practice     the 练习 surface: question number, options, picks, hint
//                exposure and the persisted practice draft entries
//   note         the 坑点笔记 textarea, save status, revision and the local
//                draft entries persisted for the thread
//   focus        what document.activeElement is, without its text content
//   selection    the textarea caret/selection or the document selection
//   layout       rects of the stable landmarks for layout-shift measurement
//
// Frame rows are deduplicated by content: an unchanged frame appends only its
// timestamp, and the driver carries the last full facts forward.

export const STATE_PROBE_FILENAME = 'state-probe.mjs'

export function stateProbeSource() {
  return `(() => {
  const SOURCE_PANEL = '[data-testid="explainer-source-compare"]'
  const BODY_STATUS = '[data-reading-body-status]'
  const READING_BLOCK = '[data-reading-block]'
  const BODY_TEXT = '[data-testid="reading-source-text"]'
  const EXPLAINER_BODY = '[data-testid="explainer-reading-body"]'
  const EXPLAINER_BLOCKED = '[data-testid="explainer-model-blocked"], [data-testid="explainer-failure"]'
  const NOTE_TEXTAREA = '#artifact-note-body'
  const SAVE_STATUS = '[data-testid="draft-save-status"]'
  const VIEW_BODY = '[data-testid="workbench-view-body"]'
  const VIEW_TAB = '[role="tab"][data-testid^="workbench-view-"]'
  const PRACTICE_PANE = '[data-testid="practice-pack-pane"]'
  const PRACTICE_BODY = '[data-testid="practice-pack-body"]'
  const PRACTICE_ACTIVE = '[data-testid="practice-active-item"]'
  const PRACTICE_BLOCKED = '[data-testid="practice-model-blocked"]'
  const NOTE_DRAFT_PREFIX = 'zhifan.study-thread.draft:v1:'
  const PRACTICE_DRAFT_PREFIX = 'zhifan.study-thread.practice-draft:v1:'
  const VIEW_STORE_PREFIX = 'zhifan.thread.workbench-view:'
  const TEXT_LIMIT = 4000

  const state = {
    installedAt: performance.now(),
    frames: [],
    activations: [],
    markers: [],
    listeners: [],
    cancelReason: null,
    probeError: null,
    closed: false,
    lastSignature: null,
  }
  window.__zhifanStateContinuity = state

  function rectOf(node) {
    if (!node) return null
    const rect = node.getBoundingClientRect()
    const round = (value) => Math.round(value * 10) / 10
    return {
      top: round(rect.top),
      bottom: round(rect.bottom),
      left: round(rect.left),
      right: round(rect.right),
      width: round(rect.width),
      height: round(rect.height),
    }
  }

  function textPrefix(value, limit) {
    const size = limit || 48
    return String(value || '')
      .replace(/[\\s\\u00a0]+/g, ' ')
      .trim()
      .slice(0, size)
  }

  function reasonOf(node, attributes) {
    if (!node) return null
    const marker = node.querySelector ? node.querySelector('[data-model-reason]') : null
    const reason = marker ? marker.getAttribute('data-model-reason') : null
    if (reason) return reason
    for (const name of attributes) {
      const own = node.getAttribute ? node.getAttribute(name) : null
      if (own) return own
    }
    return null
  }

  function threadIdOf(pathname) {
    const match = /^\\/threads\\/([^/]+)/.exec(pathname || '')
    if (!match) return null
    try {
      return decodeURIComponent(match[1])
    } catch {
      return match[1]
    }
  }

  function safeStorage(collector) {
    try {
      return collector(window.localStorage)
    } catch {
      return null
    }
  }

  function readNoteDrafts() {
    return (
      safeStorage((storage) => {
        const entries = []
        const total = Number(storage.length) || 0
        for (let index = 0; index < total; index += 1) {
          const key = storage.key(index)
          if (!key || !key.startsWith(NOTE_DRAFT_PREFIX)) continue
          const raw = storage.getItem(key)
          if (!raw) continue
          try {
            const parsed = JSON.parse(raw)
            if (!parsed || typeof parsed !== 'object') continue
            entries.push({
              noteId: typeof parsed.noteId === 'string' ? parsed.noteId : key.slice(NOTE_DRAFT_PREFIX.length),
              body: String(parsed.body || '').slice(0, TEXT_LIMIT),
              baseRevision: Number.isFinite(parsed.baseRevision) ? parsed.baseRevision : null,
              updatedAt: Number.isFinite(parsed.updatedAt) ? parsed.updatedAt : null,
            })
          } catch {
            entries.push({ noteId: key.slice(NOTE_DRAFT_PREFIX.length), body: '', baseRevision: null, updatedAt: null })
          }
        }
        entries.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
        return entries.slice(0, 10)
      }) || []
    )
  }

  function readPracticeDrafts() {
    return (
      safeStorage((storage) => {
        const entries = []
        const total = Number(storage.length) || 0
        for (let index = 0; index < total; index += 1) {
          const key = storage.key(index)
          if (!key || !key.startsWith(PRACTICE_DRAFT_PREFIX)) continue
          const raw = storage.getItem(key)
          if (!raw) continue
          try {
            const parsed = JSON.parse(raw)
            if (!parsed || typeof parsed !== 'object') continue
            entries.push({
              key: key.slice(PRACTICE_DRAFT_PREFIX.length),
              threadId: typeof parsed.threadId === 'string' ? parsed.threadId : null,
              packKey: typeof parsed.packKey === 'string' ? parsed.packKey : null,
              hintExposed: Boolean(parsed.hintExposed),
              picks: parsed.picks && typeof parsed.picks === 'object' ? parsed.picks : {},
              texts: parsed.texts && typeof parsed.texts === 'object' ? parsed.texts : {},
              updatedAt: Number.isFinite(parsed.updatedAt) ? parsed.updatedAt : null,
            })
          } catch {
            // A damaged entry is recorded as present but unreadable.
          }
        }
        entries.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0))
        return entries.slice(0, 10)
      }) || []
    )
  }

  function digest(value) {
    const text = String(value || '')
    let hash = 2166136261
    for (let index = 0; index < text.length; index += 1) {
      hash ^= text.charCodeAt(index)
      hash = Math.imul(hash, 16777619) >>> 0
    }
    return hash.toString(16)
  }

  function sourceStep(panel) {
    if (!panel) return { current: null, total: null }
    for (const node of panel.querySelectorAll('p')) {
      const text = String(node.textContent || '').trim()
      const match = /^第\\s*(\\d+)\\s*\\/\\s*(\\d+)\\s*步$/.exec(text)
      if (match) return { current: Number(match[1]), total: Number(match[2]) }
    }
    return { current: null, total: null }
  }

  function sourceFacts(viewBody) {
    const panel = document.querySelector(SOURCE_PANEL)
    if (!panel) {
      return {
        panelOpen: false,
        statusAttr: null,
        blockCount: 0,
        scrollTop: viewBody ? Math.round(viewBody.scrollTop) : null,
        scrollHeight: viewBody ? viewBody.scrollHeight : null,
        clientHeight: viewBody ? viewBody.clientHeight : null,
        skeletonPresent: Boolean(document.querySelector('[data-testid="reading-skeleton"]')),
        topBlock: null,
        visibleBlockCount: 0,
        step: { current: null, total: null },
      }
    }
    const article = panel.querySelector(BODY_STATUS)
    const bounds = viewBody ? viewBody.getBoundingClientRect() : { top: 0, bottom: window.innerHeight }
    const blocks = Array.from(panel.querySelectorAll(READING_BLOCK))
    let topBlock = null
    let visibleBlockCount = 0
    for (const block of blocks) {
      const rect = block.getBoundingClientRect()
      if (rect.bottom <= bounds.top + 4 || rect.top >= bounds.bottom - 4) continue
      visibleBlockCount += 1
      if (topBlock) continue
      const body = block.querySelector(BODY_TEXT)
      topBlock = {
        blockId: block.getAttribute('data-reading-block') || null,
        textPrefix: textPrefix(body ? body.textContent : '', 48),
        textDigest: digest(textPrefix(body ? body.textContent : '', 120)),
        topPx: Math.round(rect.top - bounds.top),
      }
    }
    return {
      panelOpen: true,
      statusAttr: article ? article.getAttribute('data-reading-body-status') : null,
      blockCount: article ? Number(article.getAttribute('data-reading-block-count') || '0') : 0,
      scrollTop: viewBody ? Math.round(viewBody.scrollTop) : null,
      scrollHeight: viewBody ? viewBody.scrollHeight : null,
      clientHeight: viewBody ? viewBody.clientHeight : null,
      skeletonPresent: Boolean(document.querySelector('[data-testid="reading-skeleton"]')),
      topBlock,
      visibleBlockCount,
      step: sourceStep(panel),
    }
  }

  function explainerFacts(onWorkbench) {
    const blocked = document.querySelector(EXPLAINER_BLOCKED)
    const readingPresent = Boolean(document.querySelector(EXPLAINER_BODY))
    const localBlocked = Boolean(document.querySelector('[data-testid="explainer-model-blocked-local"]'))
    const paneStatus = document.querySelector('[data-testid="workbench-view-status-model"]')
    const stepReadout = document.querySelector('[data-testid="explainer-step-readout"]')
    let state = 'unobserved'
    if (!onWorkbench) state = 'not_applicable'
    else if (blocked) state = 'blocked'
    else if (readingPresent) state = 'available'
    return {
      state,
      reason: blocked ? reasonOf(blocked, ['data-failure-kind', 'data-model-reason']) || 'blocked' : localBlocked ? 'model-blocked-local' : null,
      readingPresent,
      paneStatus: paneStatus ? paneStatus.getAttribute('data-state') : null,
      stepPrefix: stepReadout ? textPrefix(stepReadout.textContent, 60) : null,
    }
  }

  function practiceFacts(view, drafts) {
    const applicable = view === 'quiz'
    const pane = document.querySelector(PRACTICE_PANE)
    const activeItem = document.querySelector(PRACTICE_ACTIVE)
    const blocked = document.querySelector(PRACTICE_BLOCKED)
    const packPresent = Boolean(document.querySelector(PRACTICE_BODY))
    const navButtons = Array.from(document.querySelectorAll('nav[aria-label="题号导航"] button'))
    const currentNav = navButtons.find((button) => button.getAttribute('aria-current') === 'step') || null
    let questionNumber = null
    if (currentNav) {
      const label = currentNav.getAttribute('aria-label') || ''
      const match = /^跳到第\\s*(\\d+)\\s*题/.exec(label)
      if (match) questionNumber = Number(match[1])
      if (questionNumber === null) {
        const own = Number(String(currentNav.textContent || '').trim())
        questionNumber = Number.isFinite(own) && own > 0 ? own : null
      }
    }
    const options = []
    if (activeItem) {
      const markers = activeItem.querySelectorAll('[data-testid^="mc-checkbox-"], [data-testid^="sc-radio-"]')
      for (const marker of markers) {
        const testId = marker.getAttribute('data-testid') || ''
        const key = testId.replace(/^(mc-checkbox|sc-radio)-/, '')
        const button = marker.closest('button')
        const picked =
          button !== null &&
          (button.getAttribute('aria-pressed') === 'true' ||
            (testId.startsWith('sc-radio-') && marker.children.length > 0))
        options.push({
          key,
          label: textPrefix(button ? button.textContent : '', 80),
          picked,
        })
      }
    }
    let hintButtonLabel = null
    const buttons = pane ? Array.from(pane.querySelectorAll('button')) : []
    for (const button of buttons) {
      const label = textPrefix(button.textContent, 12)
      if (label === '查看提示' || label === '收起提示') {
        hintButtonLabel = label
        break
      }
    }
    let hintVisible = false
    if (pane) {
      const candidates = pane.querySelectorAll('div, p')
      for (const node of candidates) {
        const own = textPrefix(node.textContent, 12)
        if (own.startsWith('提示：') && String(node.textContent || '').length < 600) {
          hintVisible = true
          break
        }
      }
    }
    const threadDrafts = drafts.filter((entry) => entry && entry.threadId)
    return {
      applicable,
      panePresent: Boolean(pane),
      packPresent,
      questionNumber,
      itemCount: navButtons.length,
      activePromptPrefix: activeItem ? textPrefix(activeItem.textContent, 60) : null,
      options,
      hintVisible,
      hintButtonLabel,
      hintDraftExposed: threadDrafts.length > 0 ? Boolean(threadDrafts[0].hintExposed) : null,
      blockedReason: blocked ? reasonOf(blocked, ['data-model-reason']) || 'blocked' : null,
      draftEntries: drafts,
    }
  }

  function noteFacts() {
    const textarea = document.querySelector(NOTE_TEXTAREA)
    const saveStatus = document.querySelector(SAVE_STATUS)
    const title = saveStatus ? saveStatus.getAttribute('title') : null
    let revision = null
    if (title) {
      const match = /rev\\.(\\d+)/.exec(title)
      if (match) revision = Number(match[1])
    }
    const saveText = saveStatus ? String(saveStatus.textContent || '').trim() : null
    const conflict = Boolean(
      Array.from(document.querySelectorAll('button')).find((button) =>
        /用当前笔记保存为新版本|重新载入最新笔记/.test(String(button.textContent || '')),
      ),
    )
    return {
      textareaPresent: Boolean(textarea),
      value: textarea ? String(textarea.value || '').slice(0, TEXT_LIMIT) : '',
      revision,
      saveStatusText: saveText,
      dirty: saveText !== null && /未保存/.test(saveText),
      conflict,
      persistedDrafts: readNoteDrafts(),
    }
  }

  function focusFacts(viewBody) {
    const active = document.activeElement
    if (!active || active === document.body) {
      return { tag: 'body', id: null, testId: null, ariaLabel: null, role: null, insideWorkbench: false }
    }
    const tag = String(active.tagName || '').toLowerCase()
    const isControl = tag !== 'textarea' && tag !== 'input'
    return {
      tag,
      id: active.id || null,
      testId: active.getAttribute ? active.getAttribute('data-testid') : null,
      ariaLabel: active.getAttribute ? active.getAttribute('aria-label') : null,
      role: active.getAttribute ? active.getAttribute('role') : null,
      insideWorkbench: viewBody ? viewBody.contains(active) : false,
      labelPrefix: isControl ? textPrefix(active.textContent, 30) : null,
    }
  }

  function selectionFacts() {
    const active = document.activeElement
    const tag = active ? String(active.tagName || '').toLowerCase() : ''
    if (active && (tag === 'textarea' || tag === 'input')) {
      try {
        const start = active.selectionStart
        const end = active.selectionEnd
        if (Number.isFinite(start) && Number.isFinite(end)) {
          const value = String(active.value || '')
          return {
            source: 'textarea',
            start,
            end,
            direction: active.selectionDirection || null,
            collapsed: start === end,
            textPrefix: textPrefix(value.slice(start, end), 60),
          }
        }
      } catch {
        return { source: 'none', start: null, end: null, direction: null, collapsed: true, textPrefix: null }
      }
    }
    const selection = window.getSelection ? window.getSelection() : null
    if (selection && selection.rangeCount > 0 && !selection.isCollapsed) {
      return {
        source: 'document',
        start: selection.anchorOffset,
        end: selection.focusOffset,
        direction: null,
        collapsed: false,
        textPrefix: textPrefix(selection.toString(), 60),
      }
    }
    return { source: 'none', start: null, end: null, direction: null, collapsed: true, textPrefix: null }
  }

  function layoutFacts(viewBody) {
    const active = document.activeElement
    const selectedTab = document.querySelector(VIEW_TAB + '[aria-selected="true"]')
    return {
      viewBody: rectOf(viewBody),
      tabStrip: rectOf(document.querySelector('[aria-label="学习视图切换"]')),
      sourcePanel: rectOf(document.querySelector(SOURCE_PANEL)),
      noteTextarea: rectOf(document.querySelector(NOTE_TEXTAREA)),
      practiceItem: rectOf(document.querySelector(PRACTICE_ACTIVE)),
      focused: active && active !== document.body ? rectOf(active) : null,
    }
  }

  function facts() {
    const pathname = window.location.pathname
    const threadId = threadIdOf(pathname)
    const viewBody = document.querySelector(VIEW_BODY)
    const view = viewBody ? viewBody.getAttribute('data-view') || null : null
    const threadHeader = document.querySelector('h1[data-thread-revision]')
    const revisionAttr = threadHeader ? threadHeader.getAttribute('data-thread-revision') : null
    const threadRevision = revisionAttr && /^\\d+$/.test(revisionAttr) ? Number(revisionAttr) : null
    const onWorkbench = Boolean(viewBody)
    let page = 'other'
    if (onWorkbench) page = 'workbench'
    else if (pathname === '/threads') page = 'threads'
    else if (/^\\/analysis\\//.test(pathname)) page = 'analysis'
    const tabs = Array.from(document.querySelectorAll(VIEW_TAB)).map((tab) => ({
      id: String(tab.getAttribute('data-testid') || '').replace(/^workbench-view-/, ''),
      selected: tab.getAttribute('aria-selected') === 'true',
    }))
    const note = noteFacts()
    const storedView = threadId
      ? safeStorage((storage) => storage.getItem(VIEW_STORE_PREFIX + threadId))
      : null
    return {
      scope: { page, route: pathname, threadId, threadRevision },
      view: { active: view, tabs },
      source: sourceFacts(viewBody),
      explainer: explainerFacts(onWorkbench),
      practice: practiceFacts(view, readPracticeDrafts()),
      note: { ...note, storedView: storedView ?? null },
      focus: { active: focusFacts(viewBody) },
      selection: selectionFacts(),
      layout: layoutFacts(viewBody),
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

  function classifyTarget(target) {
    if (!target || typeof target.closest !== 'function') {
      return { tag: null, id: null, testId: null, ariaLabel: null, labelPrefix: null }
    }
    const element = target.closest('button, a, textarea, input, [role="tab"]') || target
    return {
      tag: String(element.tagName || '').toLowerCase(),
      id: element.id || null,
      testId: element.getAttribute ? element.getAttribute('data-testid') : null,
      ariaLabel: element.getAttribute ? element.getAttribute('aria-label') : null,
      labelPrefix: textPrefix(element.textContent, 30),
    }
  }

  function viewTabOf(target) {
    if (!target || typeof target.closest !== 'function') return null
    const tab = target.closest('[role="tab"][data-testid^="workbench-view-"]')
    if (!tab) return null
    return String(tab.getAttribute('data-testid') || '').replace(/^workbench-view-/, '') || null
  }

  function threadLinkOf(target) {
    if (!target || typeof target.closest !== 'function') return null
    const link = target.closest('a[href^="/threads/"]')
    if (!link) return null
    const href = link.getAttribute('href') || ''
    const match = /^\\/threads\\/([^/?#]+)/.exec(href)
    if (!match) return null
    try {
      return { threadId: decodeURIComponent(match[1]), href }
    } catch {
      return { threadId: match[1], href }
    }
  }

  function buttonLabelOf(target) {
    if (!target || typeof target.closest !== 'function') return ''
    const button = target.closest('button')
    return button ? String(button.textContent || '') : ''
  }

  const record = (type) => (event) => {
    const target = event.target
    if (!target || typeof target.closest !== 'function') return
    const textarea = document.querySelector(NOTE_TEXTAREA)
    const label = buttonLabelOf(target)
    const viewTab = viewTabOf(target)
    const threadLink = threadLinkOf(target)
    state.activations.push({
      type,
      isTrusted: event.isTrusted === true,
      atMs: performance.now(),
      key: type === 'keydown' ? event.key : null,
      target: classifyTarget(target),
      onViewTab: viewTab ? { viewId: viewTab } : null,
      onThreadLink: threadLink,
      onSourceToggle: /原文对照/.test(label) && !/收起/.test(label),
      onSourceClose: /收起原文对照/.test(label),
      inNoteTextarea: Boolean(textarea && (target === textarea || textarea.contains(target))),
    })
  }

  for (const type of ['pointerdown', 'click', 'keydown']) {
    const listener = record(type)
    document.addEventListener(type, listener, true)
    state.listeners.push([type, listener])
  }

  window.__zhifanStateContinuityMark = (kind, label, detail) => {
    state.markers.push({
      atMs: performance.now(),
      kind: String(kind || 'marker'),
      label: String(label || ''),
      detail: detail === undefined ? null : detail,
    })
    return state.markers[state.markers.length - 1].atMs
  }
  window.__zhifanStateContinuityCancel = (reason) => {
    state.cancelReason = String(reason || 'cancelled')
  }
  window.__zhifanStateContinuityStop = () => {
    state.closed = true
    state.stoppedAtMs = performance.now()
    for (const [type, listener] of state.listeners) {
      document.removeEventListener(type, listener, true)
    }
  }
  window.__zhifanStateContinuityCurrent = () => {
    for (let index = state.frames.length - 1; index >= 0; index -= 1) {
      const frame = state.frames[index]
      if (frame.facts) {
        return { atMs: state.frames[state.frames.length - 1].tMs, frameAtMs: frame.tMs, facts: frame.facts }
      }
    }
    return { atMs: state.frames.length ? state.frames[state.frames.length - 1].tMs : performance.now(), frameAtMs: null, facts: null }
  }
  window.__zhifanStateContinuitySnapshot = () => ({
    installedAt: state.installedAt,
    stoppedAtMs: state.stoppedAtMs || null,
    frames: state.frames,
    activations: state.activations,
    markers: state.markers,
    cancelReason: state.cancelReason,
    probeError: state.probeError,
  })
  requestAnimationFrame(tick)
  return true
})()`
}
