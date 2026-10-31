// Scenario D: drive the Tauri WebView2 page over CDP and read the real UI text.
// No dependencies: Node >= 22 ships a global fetch and WebSocket.
//
// usage: node cdp-check.mjs <cdpPort> <expectedUrlSubstring> <outJsonPath>
//
// Sequence (see .logs/run-e2e.ps1 scenario D):
//   attach -> wait for a rendered document -> the app auto-opens into the main
//   app because a fresh load at "/" sets autoOpen=true, so wait for the
//   "返回启动器" button that only the main app renders, click it (this clears
//   autoOpen without clearing hasBeenInApp), then read the launcher text.
// Never call Page.reload(): a reload re-seeds autoOpen=true and would throw the
// page back into the main app, unmounting the log block.

import fs from 'node:fs'

const [, , portArg, expectedUrl, outPath] = process.argv
if (!portArg || !expectedUrl || !outPath) {
  console.error('usage: node cdp-check.mjs <cdpPort> <expectedUrlSubstring> <outJsonPath>')
  process.exit(2)
}

const port = Number(portArg)
const BACKEND_MARK = 'Backend starting on port 8010'
// Deliberately unroutable probe used only to measure the Log timestamp clock.
const CALIB_URL = 'http://127.0.0.1:1/__calib_probe__'

const out = {
  ok: false,
  cdpPort: port,
  expectedUrl,
  pageUrl: null,
  urlMatches: false,
  readyState: null,
  title: null,
  rootChildCount: 0,
  backendLogSample: [],
  logLineCount: 0,
  bodyTextLength: 0,
  bodyTextHas8010: false,
  bodyTextHasBackendMsg: false,
  launcherReached: false,
  consoleErrors: [],
  exceptions: [],
  // Raw per-event records; `consoleErrors` above keeps its original shape so the
  // PowerShell harness assertions keep the same meaning.
  consoleErrorEvents: [],
  calibration: {
    probeUrl: null,
    beforeMs: null,
    afterMs: null,
    eventTimestamp: null,
    receivedAtMs: null,
    windowMs: null,
    scale: null,
    offsetMs: null,
    semantics: null,
  },
  clock: {
    nodeStartMs: Date.now(),
    pageEpochAtCalibMs: null,
  },
  error: null,
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function save() {
  fs.writeFileSync(outPath, JSON.stringify(out, null, 2), 'utf8')
}

async function findPage() {
  const deadline = Date.now() + 20000
  let lastErr = 'timeout'
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/list`)
      const list = await res.json()
      const page = Array.isArray(list) ? list.find((t) => t.type === 'page') : null
      if (page && page.webSocketDebuggerUrl) return page
    } catch (err) {
      lastErr = err && err.message ? err.message : String(err)
    }
    await sleep(300)
  }
  throw new Error(`no page target on port ${port}: ${lastErr}`)
}

function openClient(wsUrl) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(wsUrl)
    const pending = new Map()
    const handlers = []
    let nextId = 1
    let settled = false

    ws.addEventListener('message', (ev) => {
      let msg
      try {
        msg = JSON.parse(typeof ev.data === 'string' ? ev.data : String(ev.data))
      } catch {
        return
      }
      if (msg.id && pending.has(msg.id)) {
        const p = pending.get(msg.id)
        pending.delete(msg.id)
        if (msg.error) p.reject(new Error(`${msg.method || 'cdp'}: ${msg.error.message}`))
        else p.resolve(msg.result)
        return
      }
      if (msg.method) for (const h of handlers) h(msg)
    })

    ws.addEventListener('error', () => {
      if (!settled) {
        settled = true
        reject(new Error('websocket error'))
      }
    })

    ws.addEventListener('open', () => {
      settled = true
      resolve({
        send(method, params = {}) {
          const id = nextId++
          return new Promise((res, rej) => {
            pending.set(id, { resolve: res, reject: rej })
            ws.send(JSON.stringify({ id, method, params }))
            setTimeout(() => {
              if (pending.has(id)) {
                pending.delete(id)
                rej(new Error(`cdp timeout: ${method}`))
              }
            }, 20000)
          })
        },
        on(fn) {
          handlers.push(fn)
        },
        close() {
          try {
            ws.close()
          } catch {
            /* ignore */
          }
        },
      })
    })
  })
}

const SNAP_EXPR = `(() => {
  const root = document.getElementById('root')
  const backBtn = Array.from(document.querySelectorAll('button')).find(
    (b) => (b.textContent || '').trim() === '返回启动器',
  )
  return {
    readyState: document.readyState,
    title: document.title,
    href: location.href,
    rootChildCount: root ? root.children.length : 0,
    hasBackButton: Boolean(backBtn),
  }
})()`

const CLICK_EXPR = `(() => {
  const btn = Array.from(document.querySelectorAll('button')).find(
    (b) => (b.textContent || '').trim() === '返回启动器',
  )
  if (!btn) return false
  btn.click()
  return true
})()`

const READ_EXPR = `(() => {
  const details = document.querySelector('details')
  if (details) details.open = true
  const lines = Array.from(document.querySelectorAll('div.max-h-56 p')).map(
    (p) => p.textContent || '',
  )
  const body = document.body ? document.body.textContent : ''
  const root = document.getElementById('root')
  return {
    readyState: document.readyState,
    title: document.title,
    href: location.href,
    rootChildCount: root ? root.children.length : 0,
    logLines: lines.slice(0, 80),
    bodyTextLength: body.length,
    bodyHas8010: body.includes('8010'),
    bodyHasBackendMsg: body.includes('${BACKEND_MARK}'),
  }
})()`

async function evaluate(client, expression) {
  const r = await client.send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  })
  if (r.exceptionDetails) {
    const d = r.exceptionDetails
    throw new Error(`eval exception: ${d.text || ''} ${d.exception?.description || ''}`.trim())
  }
  return r.result.value
}

let client = null
try {
  const page = await findPage()
  out.pageUrl = page.url
  out.urlMatches = String(page.url || '').includes(expectedUrl)

  client = await openClient(page.webSocketDebuggerUrl)
  client.on((msg) => {
    const receivedAtMs = Date.now()
    if (msg.method === 'Runtime.consoleAPICalled') {
      const type = msg.params.type
      const text = (msg.params.args || [])
        .map((a) => (a.value !== undefined ? String(a.value) : a.description || a.type || ''))
        .join(' ')
        .slice(0, 500)
      if (type === 'error' || type === 'assert') {
        out.consoleErrors.push(text)
        out.consoleErrorEvents.push({
          channel: 'console',
          source: null,
          url: null,
          text,
          timestamp: typeof msg.params.timestamp === 'number' ? msg.params.timestamp : null,
          receivedAtMs,
        })
      }
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params.exceptionDetails || {}
      const text = String(d.exception?.description || d.text || 'unknown').slice(0, 500)
      out.exceptions.push(text)
      out.consoleErrorEvents.push({
        channel: 'exception',
        source: null,
        url: null,
        text,
        timestamp: null,
        receivedAtMs,
      })
    } else if (msg.method === 'Log.entryAdded') {
      const e = msg.params.entry || {}
      const text = String(e.text || '').slice(0, 500)
      if (e.level === 'error') {
        const isCalib = String(e.url || '').includes('/__calib_probe__')
        const timestamp = typeof e.timestamp === 'number' ? e.timestamp : null
        if (isCalib) {
          out.calibration.eventTimestamp = timestamp
          out.calibration.receivedAtMs = receivedAtMs
        } else {
          // Keep the resource URL and source: the message text alone cannot tell
          // which origin failed (backend 8010 vs the vite dev server 5173).
          const where = [e.source, e.url].filter(Boolean).join(' ')
          out.consoleErrors.push(`[log${where ? ` ${where}` : ''}] ${text}`)
        }
        out.consoleErrorEvents.push({
          channel: 'log',
          source: e.source ?? null,
          url: e.url ?? null,
          text,
          timestamp,
          receivedAtMs,
          calibration: isCalib,
        })
      }
    }
  })

  await client.send('Runtime.enable')
  await client.send('Log.enable')
  await client.send('Page.enable')

  // --- clock calibration ---------------------------------------------------
  // Log.entryAdded timestamps are the only per-event time we get, and the
  // protocol does not pin down their origin: seconds since the Unix epoch, or
  // monotonic seconds since an arbitrary point. Rather than assume, fire one
  // intentionally refused request at a known wall-clock instant and measure the
  // offset. The probe entry is excluded from `consoleErrors` so the harness
  // assertion on that array keeps its original meaning.
  out.calibration.probeUrl = CALIB_URL
  out.calibration.beforeMs = await evaluate(client, 'Date.now()')
  await evaluate(client, `fetch(${JSON.stringify(CALIB_URL)}, { cache: 'no-store' }).catch(() => null)`)
  out.calibration.afterMs = await evaluate(client, 'Date.now()')
  const calibMidMs = Math.round((out.calibration.beforeMs + out.calibration.afterMs) / 2)
  out.clock.pageEpochAtCalibMs = calibMidMs
  out.calibration.windowMs = out.calibration.afterMs - out.calibration.beforeMs
  const calibDeadline = Date.now() + 5000
  while (out.calibration.eventTimestamp === null && Date.now() < calibDeadline) {
    await sleep(100)
  }
  if (out.calibration.eventTimestamp === null) {
    out.calibration.semantics = 'unknown'
  } else {
    // Two unknowns: the unit (seconds or milliseconds) and the origin (Unix
    // epoch or a monotonic point). Try both units and keep whichever puts the
    // probe timestamp closest to the wall-clock instant we measured it at; an
    // epoch origin then shows up as a near-zero offset, a monotonic one as a
    // large offset.
    for (const scale of [1000, 1]) {
      const offsetMs = calibMidMs - out.calibration.eventTimestamp * scale
      if (out.calibration.offsetMs === null || Math.abs(offsetMs) < Math.abs(out.calibration.offsetMs)) {
        out.calibration.offsetMs = Math.round(offsetMs)
        out.calibration.scale = scale
      }
    }
    out.calibration.semantics = Math.abs(out.calibration.offsetMs) < 60000 ? 'epoch' : 'monotonic'
  }

  // 1. Wait until the webview has a rendered document.
  let snap = null
  const readyDeadline = Date.now() + 40000
  while (Date.now() < readyDeadline) {
    snap = await evaluate(client, SNAP_EXPR)
    out.readyState = snap.readyState
    out.title = snap.title
    if (snap.readyState === 'complete' && snap.rootChildCount > 0) break
    await sleep(500)
  }
  out.rootChildCount = snap ? snap.rootChildCount : 0

  // 2. Wait for the main app (auto-open) and return to the launcher.
  let clicked = false
  const backDeadline = Date.now() + 40000
  while (Date.now() < backDeadline) {
    snap = await evaluate(client, SNAP_EXPR)
    out.readyState = snap.readyState
    out.title = snap.title
    out.pageUrl = snap.href
    out.rootChildCount = snap.rootChildCount
    if (snap.hasBackButton) {
      clicked = Boolean(await evaluate(client, CLICK_EXPR))
      break
    }
    await sleep(500)
  }

  // 3. Read the launcher; the 2s status poll repopulates recent_logs.
  let read = null
  const readDeadline = Date.now() + (clicked ? 20000 : 5000)
  while (Date.now() < readDeadline) {
    read = await evaluate(client, READ_EXPR)
    if (read.bodyHasBackendMsg) break
    await sleep(500)
  }

  if (read) {
    out.readyState = read.readyState
    out.title = read.title
    out.pageUrl = read.href
    out.rootChildCount = read.rootChildCount
    out.backendLogSample = read.logLines
    out.logLineCount = read.logLines.length
    out.bodyTextLength = read.bodyTextLength
    out.bodyTextHas8010 = Boolean(read.bodyHas8010)
    out.bodyTextHasBackendMsg = Boolean(read.bodyHasBackendMsg)
  }

  // Map Log-entry timestamps onto epoch milliseconds with the measured offset.
  // Only 'log' events: they share the domain the probe was measured in.
  if (typeof out.calibration.offsetMs === 'number' && typeof out.calibration.scale === 'number') {
    for (const evt of out.consoleErrorEvents) {
      if (evt.channel === 'log' && typeof evt.timestamp === 'number') {
        evt.epochMsEstimate = Math.round(
          evt.timestamp * out.calibration.scale + out.calibration.offsetMs,
        )
        evt.isoEstimate = new Date(evt.epochMsEstimate).toISOString()
      }
    }
  }

  out.launcherReached = clicked && out.bodyTextHas8010
  out.ok = Boolean(out.urlMatches && out.rootChildCount > 0)
  if (!out.ok) out.error = 'page did not render the expected app'
} catch (err) {
  out.error = err && err.message ? err.message : String(err)
} finally {
  if (client) client.close()
  save()
}

console.log(`cdp-check: url=${out.pageUrl} ready=${out.readyState} title=${JSON.stringify(out.title)}`)
console.log(
  `cdp-check: rootChildren=${out.rootChildCount} logLines=${out.logLineCount} has8010=${out.bodyTextHas8010} hasMsg=${out.bodyTextHasBackendMsg}`,
)
console.log(
  `cdp-check: consoleErrors=${out.consoleErrors.length} exceptions=${out.exceptions.length} ok=${out.ok}`,
)
console.log(
  `cdp-check: calib probe=${out.calibration.probeUrl} rawTs=${out.calibration.eventTimestamp} scale=${out.calibration.scale} offsetMs=${out.calibration.offsetMs} semantics=${out.calibration.semantics}`,
)
for (const evt of out.consoleErrorEvents) {
  const when =
    typeof evt.epochMsEstimate === 'number' ? new Date(evt.epochMsEstimate).toISOString() : 'n/a'
  console.log(
    `cdp-check: event channel=${evt.channel} at=${when} source=${evt.source || '-'} url=${evt.url || '-'} text=${JSON.stringify(evt.text)}`,
  )
}
process.exit(out.ok ? 0 : 1)
