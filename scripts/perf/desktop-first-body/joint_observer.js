;(function (root) {
  'use strict'

  const PLACEHOLDER_TEXTS = ['正在等待教练回复…']
  const TERMINAL_RUN_STATES = new Set(['completed', 'failed', 'cancelled', 'interrupted'])
  const PAGE_CLOCK = 'page-monotonic'
  const MAX_SNAPSHOTS = 2000
  const MAX_SCROLL_EVENTS = 400
  const MAX_FORMULA_EVENTS = 600

  function round(value, digits) {
    const factor = 10 ** (digits ?? 3)
    return Math.round(value * factor) / factor
  }

  function epochNow() {
    return performance.timeOrigin + performance.now()
  }

  function pageStamp() {
    return { clock: PAGE_CLOCK, t: performance.now(), epochMs: epochNow() }
  }

  function textOf(element) {
    if (!element) return ''
    if (typeof element.innerText === 'string') return element.innerText
    return element.textContent ?? ''
  }

  function classifyMathNodes(nodes, baselineIds) {
    const out = []
    for (const node of nodes ?? []) {
      if (!node || node.id === undefined || node.id === null) continue
      if (baselineIds && baselineIds.has(node.id)) continue
      out.push(node)
    }
    return out
  }

  class FormulaLedger {
    constructor(options) {
      const settings = options ?? {}
      this.present = new Map()
      this.seenIds = new Map()
      this.sourceAdds = new Map()
      this.removedBySource = new Map()
      this.events = []
      this.eventsLimit = settings.eventsLimit ?? MAX_FORMULA_EVENTS
      this.heightThreshold = settings.heightThreshold ?? 0.5
      this.droppedEvents = 0
    }

    update(nodes, stamp) {
      const events = []
      const incoming = new Map()
      for (const raw of nodes ?? []) {
        if (!raw || raw.id === undefined || raw.id === null) continue
        const node = {
          id: raw.id,
          testId: raw.testId ?? null,
          source: String(raw.source ?? ''),
          height: typeof raw.height === 'number' ? raw.height : null,
          top: typeof raw.top === 'number' ? raw.top : null,
        }
        incoming.set(node.id, node)
      }
      for (const [id, previous] of Array.from(this.present.entries())) {
        if (incoming.has(id)) continue
        const event = {
          ...stamp,
          kind: 'removed',
          id,
          testId: previous.testId,
          source: previous.source,
        }
        events.push(event)
        this.removedBySource.set(previous.source, { id, ...stamp })
        this.present.delete(id)
      }
      for (const [id, node] of incoming.entries()) {
        const previous = this.present.get(id)
        if (!previous) {
          const prior = this.removedBySource.get(node.source)
          const adds = (this.sourceAdds.get(node.source) ?? 0) + 1
          this.sourceAdds.set(node.source, adds)
          const event = {
            ...stamp,
            kind: 'added',
            id,
            testId: node.testId,
            source: node.source,
            sourceAppearanceIndex: adds,
            retypeset: adds > 1,
            replacedId: prior ? prior.id : null,
            gapMs: null,
            flicker: false,
          }
          if (prior) {
            event.flicker = true
            const priorEpoch = typeof prior.epochMs === 'number' ? prior.epochMs : null
            if (priorEpoch !== null && typeof stamp.epochMs === 'number') {
              event.gapMs = round(stamp.epochMs - priorEpoch, 3)
            }
            this.removedBySource.delete(node.source)
          }
          events.push(event)
          this.present.set(id, node)
          this.seenIds.set(id, { source: node.source, testId: node.testId })
          continue
        }
        if (previous.source !== node.source || previous.testId !== node.testId) {
          events.push({
            ...stamp,
            kind: 'source-changed',
            id,
            fromSource: previous.source,
            toSource: node.source,
            fromTestId: previous.testId,
            toTestId: node.testId,
          })
        }
        if (
          typeof previous.height === 'number' &&
          typeof node.height === 'number' &&
          Math.abs(node.height - previous.height) > this.heightThreshold
        ) {
          events.push({
            ...stamp,
            kind: 'height-changed',
            id,
            source: node.source,
            testId: node.testId,
            fromHeight: previous.height,
            toHeight: node.height,
            deltaHeight: round(node.height - previous.height, 3),
          })
        }
        this.present.set(id, node)
      }
      for (const event of events) {
        if (this.events.length < this.eventsLimit) this.events.push(event)
        else this.droppedEvents += 1
      }
      return events
    }

    snapshot() {
      return Array.from(this.present.values())
    }
  }

  function scrollReading(element) {
    if (!element) return null
    const scrollTop = typeof element.scrollTop === 'number' ? element.scrollTop : null
    const scrollHeight = typeof element.scrollHeight === 'number' ? element.scrollHeight : null
    const clientHeight = typeof element.clientHeight === 'number' ? element.clientHeight : null
    if (scrollTop === null || scrollHeight === null || clientHeight === null) return null
    return {
      scrollTop: round(scrollTop),
      scrollHeight: round(scrollHeight),
      clientHeight: round(clientHeight),
      distanceFromBottom: round(scrollHeight - scrollTop - clientHeight),
    }
  }

  function installBrowserObserver() {
    if (root.__zhifanJoint) return 'already installed'
    let nextMathId = 0
    let scrollElement = null
    const state = {
      installedAt: pageStamp(),
      armed: null,
      send: null,
      terminalFrame: null,
      baselineMathIds: new Set(),
      baselineAssistantMessages: new Set(),
      baselineRunState: null,
      seenActive: false,
      snapshots: [],
      droppedSnapshots: 0,
      scrollEvents: [],
      droppedScrollEvents: 0,
      ledger: new FormulaLedger(),
      rafHandle: null,
      frameCount: 0,
      postTerminalFrames: 0,
      stopped: true,
    }

    function runState() {
      const element = document.querySelector('[data-testid=agent-run-state]')
      if (!element) return null
      return {
        state: element.getAttribute('data-state'),
        text: textOf(element).replace(/\s+/g, ' ').trim(),
      }
    }

    function freshAssistantMessage() {
      const messages = Array.from(document.querySelectorAll('[data-testid=agent-message-assistant]'))
      const fresh = messages.filter((item) => !state.baselineAssistantMessages.has(item))
      return fresh.length > 0 ? fresh[fresh.length - 1] : null
    }

    function activeBodyRoot() {
      const reply = document.querySelector('[data-testid=agent-reply]')
      if (reply) return reply
      return freshAssistantMessage()
    }

    function bodyElement() {
      const reply = document.querySelector('[data-testid=agent-reply]')
      if (reply) return reply
      const message = freshAssistantMessage()
      if (!message) return null
      const direct = Array.from(message.children).find((child) => child.tagName === 'DIV')
      return direct ?? message
    }

    function bodyReading() {
      const element = bodyElement()
      if (!element) return { present: false, chars: 0, trimmedChars: 0 }
      const text = textOf(element)
      const trimmed = text.trim()
      if (trimmed === '' || PLACEHOLDER_TEXTS.includes(trimmed)) {
        return { present: true, chars: text.length, trimmedChars: 0 }
      }
      return { present: true, chars: text.length, trimmedChars: trimmed.length }
    }

    function scanMathNodes() {
      const scope = activeBodyRoot()
      if (!scope) return []
      const elements = Array.from(
        scope.querySelectorAll('[data-testid=math-inline],[data-testid=math-block]'),
      )
      if (scope.getAttribute && ['math-inline', 'math-block'].includes(scope.getAttribute('data-testid'))) {
        elements.unshift(scope)
      }
      const nodes = []
      for (const element of elements) {
        if (!element.__zhifanJointMathId) {
          nextMathId += 1
          element.__zhifanJointMathId = nextMathId
        }
        const rect = typeof element.getBoundingClientRect === 'function' ? element.getBoundingClientRect() : null
        nodes.push({
          id: element.__zhifanJointMathId,
          testId: element.getAttribute('data-testid'),
          source: element.getAttribute('data-math-source') || '',
          height: rect ? round(rect.height, 3) : null,
          top: rect ? round(rect.top, 3) : null,
        })
      }
      return classifyMathNodes(nodes, state.baselineMathIds)
    }

    function updateFormula(stamp) {
      if (!state.armed || state.send === null) return []
      return state.ledger.update(scanMathNodes(), stamp)
    }

    function scrollContainer() {
      return document.querySelector('[data-testid=agent-messages]')
    }

    function onScroll() {
      if (!state.armed || state.send === null) return
      const reading = scrollReading(scrollContainer())
      if (!reading) return
      if (state.scrollEvents.length >= MAX_SCROLL_EVENTS) {
        state.droppedScrollEvents += 1
        return
      }
      state.scrollEvents.push({ ...pageStamp(), ...reading })
    }

    function ensureScrollListener() {
      const current = scrollContainer()
      if (!current || current === scrollElement) return
      if (scrollElement) scrollElement.removeEventListener('scroll', onScroll)
      scrollElement = current
      scrollElement.addEventListener('scroll', onScroll, { passive: true })
    }

    function takeSnapshot(stamp) {
      const run = runState()
      const body = bodyReading()
      const scroll = scrollReading(scrollContainer())
      const math = scanMathNodes().map((node) => ({
        id: node.id,
        testId: node.testId,
        source: node.source,
      }))
      state.frameCount += 1
      return {
        ...stamp,
        frame: state.frameCount,
        bodyChars: body.chars,
        bodyTrimmedChars: body.trimmedChars,
        bodyPresent: body.present,
        scroll,
        math,
        runState: run ? run.state : null,
      }
    }

    function schedule() {
      if (state.stopped) return
      state.rafHandle = requestAnimationFrame(step)
    }

    function step() {
      if (!state.armed || state.send === null) return
      const stamp = pageStamp()
      ensureScrollListener()
      updateFormula(stamp)
      const snapshot = takeSnapshot(stamp)
      if (state.snapshots.length < MAX_SNAPSHOTS) state.snapshots.push(snapshot)
      else state.droppedSnapshots += 1
      const run = runState()
      if (!state.seenActive && run && !TERMINAL_RUN_STATES.has(run.state)) state.seenActive = true
      if (state.seenActive && state.terminalFrame === null && run && TERMINAL_RUN_STATES.has(run.state)) {
        state.terminalFrame = { ...pageStamp(), state: run.state, text: run.text }
      }
      if (state.terminalFrame !== null) {
        state.postTerminalFrames += 1
        if (state.postTerminalFrames >= 8) {
          stopSampling()
          return
        }
      } else if (typeof stamp.t === 'number' && state.send && stamp.t - state.send.t > 15000) {
        stopSampling()
        return
      }
      schedule()
    }

    function stopSampling() {
      state.stopped = true
      if (state.rafHandle !== null) {
        cancelAnimationFrame(state.rafHandle)
        state.rafHandle = null
      }
    }

    function arm(options) {
      const settings = options ?? {}
      stopSampling()
      state.armed = {
        ...pageStamp(),
        requestId: settings.requestId ?? null,
        promptSha256: settings.promptSha256 ?? null,
        promptLength: typeof settings.prompt === 'string' ? settings.prompt.length : null,
      }
      state.send = null
      state.terminalFrame = null
      state.baselineAssistantMessages = new Set(
        Array.from(document.querySelectorAll('[data-testid=agent-message-assistant]')),
      )
      state.baselineMathIds = new Set()
      const current = runState()
      state.baselineRunState = current ? current.state : null
      state.seenActive = false
      state.snapshots = []
      state.droppedSnapshots = 0
      state.scrollEvents = []
      state.droppedScrollEvents = 0
      state.ledger = new FormulaLedger()
      state.frameCount = 0
      state.postTerminalFrames = 0
      state.stopped = true
      ensureScrollListener()
      return state.armed
    }

    function onSubmitCapture() {
      if (!state.armed || state.send !== null) return
      state.baselineAssistantMessages = new Set(
        Array.from(document.querySelectorAll('[data-testid=agent-message-assistant]')),
      )
      const current = runState()
      state.baselineRunState = current ? current.state : null
      state.seenActive = false
      state.send = pageStamp()
      state.stopped = false
      schedule()
    }

    document.addEventListener('submit', onSubmitCapture, true)
    const mutationObserver = new MutationObserver(() => {
      if (!state.armed || state.send === null) return
      updateFormula(pageStamp())
    })
    mutationObserver.observe(document.documentElement, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['data-state', 'data-math-source', 'class', 'style', 'hidden'],
    })

    function exportJointTrace() {
      return {
        installedAt: state.installedAt,
        timeOriginMs: performance.timeOrigin,
        armed: state.armed,
        send: state.send,
        terminalFrame: state.terminalFrame,
        baselineMathIds: Array.from(state.baselineMathIds),
        snapshots: state.snapshots.slice(),
        droppedSnapshots: state.droppedSnapshots,
        scrollEvents: state.scrollEvents.slice(),
        droppedScrollEvents: state.droppedScrollEvents,
        formulaEvents: state.ledger.events.slice(),
        formulaEventsDropped: state.ledger.droppedEvents,
        formulaSourceAdds: Object.fromEntries(state.ledger.sourceAdds.entries()),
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
      clock: PAGE_CLOCK,
      arm,
      exportJointTrace,
      FormulaLedger,
      scrollReading,
      classifyMathNodes,
    }
    root.__zhifanJoint = api
    root.ZhifanJoint = api
    return 'installed'
  }

  const publicApi = {
    PAGE_CLOCK,
    TERMINAL_RUN_STATES,
    FormulaLedger,
    scrollReading,
    classifyMathNodes,
    install: installBrowserObserver,
    installBrowserObserver,
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = publicApi
  }
  if (!root.__zhifanJoint) root.ZhifanJoint = publicApi
  if (root.__zhifanJointAutoInstall) installBrowserObserver()
})(typeof globalThis !== 'undefined' ? globalThis : this)
