(function (root) {
  'use strict'

  const PLACEHOLDER_TEXTS = ['正在等待教练回复…']
  const TERMINAL_RUN_STATES = new Set(['completed', 'failed', 'cancelled', 'interrupted'])

  function trimWhitespace(text) {
    return String(text ?? '').trim()
  }

  function firstNonWhitespaceCharacter(text) {
    const trimmed = trimWhitespace(text)
    if (!trimmed) return null
    return Array.from(trimmed)[0] ?? null
  }

  function classifyBodyText(text, placeholders) {
    const source = String(text ?? '')
    const trimmed = source.trim()
    if (trimmed === '') {
      return {
        kind: source.length > 0 ? 'whitespace' : 'empty',
        char: null,
        trimmedLength: 0,
        placeholder: false,
      }
    }
    const placeholderSet = placeholders ?? PLACEHOLDER_TEXTS
    if (placeholderSet.includes(trimmed)) {
      return {
        kind: 'placeholder',
        char: null,
        trimmedLength: trimmed.length,
        placeholder: true,
      }
    }
    return {
      kind: 'body',
      char: Array.from(trimmed)[0] ?? null,
      trimmedLength: trimmed.length,
      placeholder: false,
    }
  }

  function comparableIntervalMs(left, right) {
    if (!left || !right) return null
    if (typeof left.t !== 'number' || typeof right.t !== 'number') return null
    if (left.clock !== right.clock) return null
    return right.t - left.t
  }

  class FirstBodyDetector {
    constructor(options) {
      const settings = options ?? {}
      this.placeholders = (settings.placeholders ?? PLACEHOLDER_TEXTS).map((item) => item.trim())
      this.first = null
      this.ignored = []
      this.ignoredLimit = settings.ignoredLimit ?? 200
    }

    classify(text) {
      return classifyBodyText(text, this.placeholders)
    }

    observe(snapshot) {
      const observation = snapshot ?? {}
      const visible = observation.bodyVisible !== false
      const bodyText = visible ? String(observation.bodyText ?? '') : ''
      const classified = this.classify(bodyText)
      if (classified.kind !== 'body') {
        this.rememberIgnored({
          t: observation.t ?? null,
          epochMs: observation.epochMs ?? null,
          source: observation.source ?? null,
          kind: classified.kind,
          statusText: observation.statusText ?? null,
          toolText: observation.toolText ?? null,
          bodyVisible: visible,
        })
        return { triggered: false, kind: classified.kind }
      }
      if (this.first !== null) {
        return { triggered: false, kind: 'body', existing: true }
      }
      this.first = {
        t: observation.t ?? null,
        epochMs: observation.epochMs ?? null,
        source: observation.source ?? null,
        char: classified.char,
        trimmedLength: classified.trimmedLength,
      }
      return { triggered: true, kind: 'body', first: this.first }
    }

    rememberIgnored(entry) {
      if (this.ignored.length >= this.ignoredLimit) return
      const before = this.ignored[this.ignored.length - 1]
      if (
        before &&
        before.kind === entry.kind &&
        before.source === entry.source &&
        before.statusText === entry.statusText &&
        before.toolText === entry.toolText &&
        before.bodyVisible === entry.bodyVisible
      ) {
        return
      }
      this.ignored.push(entry)
    }
  }

  function epochNow() {
    return performance.timeOrigin + performance.now()
  }

  function elementVisible(element) {
    if (!element || !element.isConnected) return false
    const style = getComputedStyle(element)
    if (style.display === 'none' || style.visibility === 'hidden') return false
    if (style.opacity !== '' && Number(style.opacity) === 0) return false
    if (typeof element.getClientRects === 'function' && element.getClientRects().length === 0) {
      return false
    }
    const dock = element.closest('#agent-dock')
    if (dock) {
      const dockStyle = getComputedStyle(dock)
      if (dockStyle.display === 'none' || dockStyle.visibility === 'hidden') return false
    }
    return true
  }

  function textOf(element) {
    if (!element) return ''
    if (typeof element.innerText === 'string') return element.innerText
    return element.textContent ?? ''
  }

  function assistantBodyElement(message) {
    if (!message) return null
    const direct = message.querySelector('p.whitespace-pre-wrap')
    if (direct) return direct
    const paragraphs = Array.from(message.querySelectorAll('p')).filter((item) => {
      if (item.getAttribute('data-testid')) return false
      const text = textOf(item).trim()
      return text !== '' && text !== '知返' && !text.startsWith('没有完成')
    })
    return paragraphs.length > 0 ? paragraphs[paragraphs.length - 1] : null
  }

  function installBrowserObserver() {
    if (root.__zhifanFirstBody) return 'already installed'

    const detector = new FirstBodyDetector()
    const state = {
      installedAt: { clock: 'page-monotonic', t: performance.now(), epochMs: epochNow() },
      armed: null,
      send: null,
      first: null,
      terminal: null,
      baselineMessages: new Set(),
      baselineRunState: null,
      seenActiveRun: false,
      trace: [],
      waiters: [],
      terminalWaiters: [],
    }

    function record(kind, detail) {
      state.trace.push({
        clock: 'page-monotonic',
        t: performance.now(),
        epochMs: epochNow(),
        kind,
        detail: detail ?? null,
      })
      if (state.trace.length > 400) state.trace.splice(0, state.trace.length - 400)
    }

    function runState() {
      const element = document.querySelector('[data-testid=agent-run-state]')
      if (!element) return null
      return {
        state: element.getAttribute('data-state'),
        text: textOf(element).replace(/\s+/g, ' ').trim(),
      }
    }

    function toolState() {
      const element = document.querySelector('[data-testid=agent-tool-actions]')
      if (!element) return null
      return {
        state: element.getAttribute('data-state'),
        text: textOf(element).replace(/\s+/g, ' ').trim(),
      }
    }

    function readDomObservation() {
      const run = runState()
      const tool = toolState()
      const statusText = run ? run.text : null
      const toolText = tool ? tool.text : null
      const reply = document.querySelector('[data-testid=agent-reply]')
      if (reply) {
        return {
          t: performance.now(),
          epochMs: epochNow(),
          source: 'agent-reply',
          bodyText: textOf(reply),
          bodyVisible: elementVisible(reply),
          statusText,
          toolText,
          runState: run ? run.state : null,
        }
      }
      const messages = Array.from(document.querySelectorAll('[data-testid=agent-message-assistant]'))
      const fresh = messages.filter((item) => !state.baselineMessages.has(item))
      if (fresh.length > 0) {
        const message = fresh[fresh.length - 1]
        const body = assistantBodyElement(message)
        if (body) {
          return {
            t: performance.now(),
            epochMs: epochNow(),
            source: 'agent-message-assistant',
            bodyText: textOf(body),
            bodyVisible: elementVisible(body),
            statusText,
            toolText,
            runState: run ? run.state : null,
          }
        }
      }
      const assistantHistory = messages.filter((item) => state.baselineMessages.has(item))
      const lastHistory = assistantHistory[assistantHistory.length - 1]
      const historyBody = assistantBodyElement(lastHistory)
      return {
        t: performance.now(),
        epochMs: epochNow(),
        source: 'status-only',
        bodyText: historyBody ? textOf(historyBody) : '',
        bodyVisible: false,
        statusText,
        toolText,
        runState: run ? run.state : null,
      }
    }

    function schedulePaintFrames(firstBody) {
      requestAnimationFrame(() => {
        const frameOne = { clock: 'page-monotonic', t: performance.now(), epochMs: epochNow() }
        if (!state.first) return
        state.first.frameOne = frameOne
        record('first-body-frame-one', { frameOne })
        requestAnimationFrame(() => {
          const frameTwo = { clock: 'page-monotonic', t: performance.now(), epochMs: epochNow() }
          if (!state.first) return
          state.first.frameTwo = frameTwo
          state.first.frameTwoKind = 'page-raf-proxy-not-os-present'
          record('first-body-frame-two', { frameTwo })
          state.first.complete = true
          const waiters = state.waiters
          state.waiters = []
          const snapshot = exportedFirst()
          for (const waiter of waiters) waiter(snapshot)
        })
      })
    }

    function sample() {
      if (!state.armed || state.send === null) return
      const current = runState()
      if (!state.seenActiveRun) {
        if (!current || TERMINAL_RUN_STATES.has(current.state)) return
        state.seenActiveRun = true
      }
      const observation = readDomObservation()
      const before = detector.first
      const verdict = detector.observe(observation)
      if (verdict.kind !== 'body') {
        const last = state.trace[state.trace.length - 1]
        if (!last || last.kind !== `ignored-${verdict.kind}` || last.detail?.source !== observation.source) {
          record(`ignored-${verdict.kind}`, {
            source: observation.source,
            bodyVisible: observation.bodyVisible,
            runState: observation.runState,
            statusText: observation.statusText,
            toolText: observation.toolText,
          })
        }
        return
      }
      if (before === null && detector.first !== null) {
        const observed = detector.first
        const first = {
          clock: 'page-monotonic',
          t: observed.t,
          epochMs: observed.epochMs,
          source: observed.source,
          char: observed.char,
          trimmedLength: observed.trimmedLength,
          frameOne: null,
          frameTwo: null,
          complete: false,
        }
        state.first = first
        record('first-body', {
          source: first.source,
          char: first.char,
          trimmedLength: first.trimmedLength,
          firstAt: first.t,
        })
        schedulePaintFrames(first)
      }
    }

    function arm(options) {
      const settings = options ?? {}
      detector.first = null
      detector.ignored.length = 0
      state.armed = {
        at: { clock: 'page-monotonic', t: performance.now(), epochMs: epochNow() },
        promptLength: typeof settings.prompt === 'string' ? settings.prompt.length : null,
      }
      state.send = null
      state.first = null
      state.terminal = null
      state.baselineMessages = new Set(
        Array.from(document.querySelectorAll('[data-testid=agent-message-assistant]')),
      )
      const current = runState()
      state.baselineRunState = current ? current.state : null
      state.seenActiveRun = false
      state.trace = []
      record('armed', { promptLength: state.armed.promptLength })
      return state.armed
    }

    function onSubmitCapture() {
      if (!state.armed || state.send !== null) return
      const current = runState()
      state.baselineRunState = current ? current.state : null
      state.seenActiveRun = false
      const at = { clock: 'page-monotonic', t: performance.now(), epochMs: epochNow() }
      state.send = at
      record('send-submit', { t: at.t })
      queueMicrotask(sample)
    }

    document.addEventListener('submit', onSubmitCapture, true)
    const mutationObserver = new MutationObserver(() => {
      sample()
      const run = runState()
      if (
        state.send !== null &&
        state.seenActiveRun &&
        state.terminal === null &&
        run &&
        TERMINAL_RUN_STATES.has(run.state)
      ) {
        state.terminal = {
          clock: 'page-monotonic',
          t: performance.now(),
          epochMs: epochNow(),
          state: run.state,
          text: run.text,
        }
        record('terminal', { state: run.state })
        for (const waiter of state.terminalWaiters) waiter(state.terminal)
        state.terminalWaiters = []
      }
    })
    mutationObserver.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['data-state', 'class', 'style', 'hidden'],
    })

    function exportedFirst() {
      if (!state.first) return null
      return { ...state.first }
    }

    function waitForFirstBody(timeoutMs) {
      if (state.first && state.first.complete) {
        return Promise.resolve({ ...exportedFirst(), timedOut: false })
      }
      const budget = typeof timeoutMs === 'number' && timeoutMs > 0 ? timeoutMs : 15000
      return new Promise((resolve) => {
        let settled = false
        let timer = null
        const onFirst = (value) => finish({ ...value, timedOut: false })
        const finish = (value) => {
          if (settled) return
          settled = true
          if (timer !== null) clearTimeout(timer)
          const index = state.waiters.indexOf(onFirst)
          if (index >= 0) state.waiters.splice(index, 1)
          resolve(value)
        }
        state.waiters.push(onFirst)
        timer = setTimeout(() => {
          finish(state.first ? { ...exportedFirst(), timedOut: true } : { timedOut: true })
        }, budget)
      })
    }

    function waitForTerminal(timeoutMs) {
      if (state.terminal !== null) return Promise.resolve({ ...state.terminal, timedOut: false })
      const budget = typeof timeoutMs === 'number' && timeoutMs > 0 ? timeoutMs : 20000
      return new Promise((resolve) => {
        let settled = false
        let timer = null
        const onTerminal = (value) => finish({ ...value, timedOut: false })
        const finish = (value) => {
          if (settled) return
          settled = true
          if (timer !== null) clearTimeout(timer)
          const index = state.terminalWaiters.indexOf(onTerminal)
          if (index >= 0) state.terminalWaiters.splice(index, 1)
          resolve(value)
        }
        state.terminalWaiters.push(onTerminal)
        timer = setTimeout(() => finish({ timedOut: true }), budget)
      })
    }

    function exportTrace() {
      const origin = performance.timeOrigin
      return {
        installedAt: state.installedAt,
        timeOriginMs: origin,
        armed: state.armed,
        send: state.send,
        first: exportedFirst(),
        terminal: state.terminal,
        ignored: detector.ignored.slice(),
        trace: state.trace.slice(),
        location: location.href,
        userAgent: navigator.userAgent,
        viewport: {
          innerWidth,
          innerHeight,
          devicePixelRatio,
        },
      }
    }

    const api = {
      installed: true,
      detector,
      arm,
      sample,
      waitForFirstBody,
      waitForTerminal,
      exportTrace,
      classifyBodyText,
      comparableIntervalMs,
      exportedFirst,
    }
    root.__zhifanFirstBody = api
    root.ZhifanFirstBody = api
    record('installed', null)
    return 'installed'
  }

  const publicApi = {
    PLACEHOLDER_TEXTS,
    TERMINAL_RUN_STATES,
    FirstBodyDetector,
    classifyBodyText,
    comparableIntervalMs,
    firstNonWhitespaceCharacter,
    trimWhitespace,
    installBrowserObserver,
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = publicApi
  }
  if (!root.__zhifanFirstBody) root.ZhifanFirstBody = publicApi
  if (root.__zhifanFirstBodyAutoInstall) installBrowserObserver()
})(typeof globalThis !== 'undefined' ? globalThis : this)
