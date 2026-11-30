import { createHash } from 'node:crypto'
import { readdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { parseArgs } from 'node:util'

const { values } = parseArgs({ options: {
  url: { type: 'string' },
  port: { type: 'string' },
  output: { type: 'string' },
  dist: { type: 'string' },
  'source-git-sha': { type: 'string' },
  'backend-kind': { type: 'string' },
  dataset: { type: 'string' },
  runs: { type: 'string', default: '5' },
} })

const instrument = `(() => {
  const evidence = { timeOrigin: performance.timeOrigin, shellMs: null, fcpMs: null, longTasks: [] }
  window.__zhifanPerf = evidence
  const observer = new MutationObserver(() => {
    if (document.querySelector('[data-shell-leaf="center"]')) {
      evidence.shellMs = performance.now()
      observer.disconnect()
    }
  })
  observer.observe(document, { childList: true, subtree: true })
  new PerformanceObserver(list => {
    for (const entry of list.getEntries()) {
      if (entry.name === 'first-contentful-paint') evidence.fcpMs = entry.startTime
    }
  }).observe({ type: 'paint', buffered: true })
  new PerformanceObserver(list => {
    for (const entry of list.getEntries()) evidence.longTasks.push(entry.duration)
  }).observe({ type: 'longtask', buffered: true })
})()`

function isLoopback(url) {
  return ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
}

async function hashBundle(root) {
  const hash = createHash('sha256')
  async function visit(relative) {
    const directory = join(root, relative)
    const entries = await readdir(directory, { withFileTypes: true })
    const byName = new Map(entries.map(entry => [entry.name, entry]))
    for (const name of [...byName.keys()].sort()) {
      const entry = byName.get(name)
      const path = [relative, name].filter(Boolean).join('/')
      if (entry.isDirectory()) await visit(path)
      else if (entry.isFile()) hash.update(`${path}\0${createHash('sha256').update(await readFile(join(root, path))).digest('hex')}\n`)
      else throw new Error(`Unexpected entry in production bundle: ${path}`)
    }
  }
  await visit('')
  return hash.digest('hex')
}

async function fetchCdp(port, path, method = 'GET') {
  const response = await fetch(`http://127.0.0.1:${port}${path}`, {
    method, signal: AbortSignal.timeout(3000), redirect: 'error',
  })
  if (!response.ok) throw new Error(`CDP discovery returned HTTP ${response.status}`)
  return response
}

async function connect(target, onEvent) {
  const address = new URL(target.webSocketDebuggerUrl)
  if (!isLoopback(address) || address.protocol !== 'ws:') throw new Error('Expected local CDP websocket.')
  const socket = new WebSocket(address)
  const pending = new Map()
  let id = 0
  await new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      socket.close()
      reject(new Error('CDP connection timed out.'))
    }, 3000)
    socket.addEventListener('open', () => { clearTimeout(timer); resolve() }, { once: true })
    socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('CDP connection failed.')) }, { once: true })
  })
  socket.addEventListener('message', ({ data }) => {
    const message = JSON.parse(data)
    if (message.id === undefined) { onEvent(message); return }
    const reply = pending.get(message.id)
    if (!reply) return
    pending.delete(message.id)
    clearTimeout(reply.timer)
    if (message.error) reply.reject(new Error(message.error.message))
    else reply.resolve(message.result)
  })
  return {
    send(method, params = {}) {
      return new Promise((resolve, reject) => {
        const requestId = ++id
        const timer = setTimeout(() => {
          pending.delete(requestId)
          reject(new Error(`CDP ${method} timed out.`))
        }, 3000)
        pending.set(requestId, { resolve, reject, timer })
        socket.send(JSON.stringify({ id: requestId, method, params }))
      })
    },
    close() { socket.close() },
  }
}

async function measure() {
  const sha = values['source-git-sha']
  const backend = values['backend-kind']
  const port = Number(values.port)
  const count = Number(values.runs)
  if (!/^[0-9a-f]{40}$/i.test(sha ?? '') || !['uvicorn', 'packaged-http'].includes(backend) ||
      !values.output || !values.dist || !values.dataset || !values.url ||
      !Number.isInteger(port) || port < 1 || port > 65535 || !Number.isInteger(count) || count < 1 || count > 50) {
    throw new Error('Required options: --url, --port, --output, --dist, --source-git-sha, --backend-kind uvicorn|packaged-http, --dataset. --runs defaults to 5.')
  }
  const url = new URL(values.url)
  if (!isLoopback(url) || url.protocol !== 'http:') throw new Error('Serve the production bundle over loopback HTTP.')
  let target
  try {
    target = await (await fetchCdp(port, '/json/new?about:blank', 'PUT')).json()
  } catch (error) {
    throw new Error(`Local CDP unavailable on port ${port}. Start a dedicated Chromium process with remote debugging.`, { cause: error })
  }
  let cdp
  try {
    const response = await fetch(url, { signal: AbortSignal.timeout(3000), redirect: 'error' })
    const localIndex = await readFile(join(values.dist, 'index.html'))
    if (!response.ok || !localIndex.equals(Buffer.from(await response.arrayBuffer()))) {
      throw new Error('The served entry HTML differs from the provided production bundle.')
    }
    const bundleSha = await hashBundle(values.dist)
    const inflight = new Map()
    const completed = []
    let lastActivity = 0
    cdp = await connect(target, ({ method, params }) => {
      if (method === 'Network.requestWillBeSent') {
        const request = new URL(params.request.url)
        if (!isLoopback(request) || !request.pathname.startsWith('/api/') || params.request.method === 'OPTIONS') return
        inflight.set(params.requestId, params.timestamp)
        lastActivity = performance.now()
      } else if (method === 'Network.loadingFinished' || method === 'Network.loadingFailed') {
        if (!inflight.has(params.requestId)) return
        completed.push({ timestamp: params.timestamp, failed: method === 'Network.loadingFailed' })
        inflight.delete(params.requestId)
        lastActivity = performance.now()
      }
    })
    await cdp.send('Page.enable')
    await cdp.send('Network.enable')
    await cdp.send('Performance.enable')
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: instrument })
    const samples = []
    let previousOrigin
    for (let iteration = 1; iteration <= count; iteration++) {
      inflight.clear()
      completed.length = 0
      const start = performance.now()
      const nav = iteration === 1 ? await cdp.send('Page.navigate', { url: url.href }) : await cdp.send('Page.reload')
      if (nav?.errorText) throw new Error(`Browser navigation failed: ${nav.errorText}`)
      let sample
      while (performance.now() - start < 30000) {
        await delay(100)
        const { result } = await cdp.send('Runtime.evaluate', { expression: 'window.__zhifanPerf', returnByValue: true })
        const page = result.value
        if (!page || page.timeOrigin === previousOrigin || page.fcpMs === null || page.shellMs === null ||
            completed.length === 0 || inflight.size > 0 || performance.now() - lastActivity < 500) continue
        const timing = await cdp.send('Performance.getMetrics').catch(() => ({ metrics: [] }))
        const navigationStart = timing.metrics.find(metric => metric.name === 'NavigationStart')?.value
        previousOrigin = page.timeOrigin
        sample = {
          iteration, fcp_ms: page.fcpMs, shell_dom_ms: page.shellMs,
          api_requests: completed.length,
          api_transport_failures: completed.filter(request => request.failed).length,
          last_api_end_ms: navigationStart === undefined ? null : 1000 * (Math.max(...completed.map(request => request.timestamp)) - navigationStart),
          long_tasks: page.longTasks.length,
          long_task_total_ms: page.longTasks.reduce((sum, duration) => sum + duration, 0),
        }
        break
      }
      if (!sample || sample.last_api_end_ms === null || sample.last_api_end_ms < 0 || sample.api_transport_failures) {
        throw new Error(`Browser sample ${iteration} failed to record complete timings.`)
      }
      samples.push(sample)
    }
    await writeFile(values.output, JSON.stringify({
      measurement: 'chromium-http-proxy', source_git_sha: sha.toLowerCase(), bundle_sha256: bundleSha,
      backend_kind: backend, dataset: values.dataset, samples,
    }, null, 2) + '\n', { flag: 'wx' })
    console.log(`recorded ${samples.length} Chromium HTTP samples in ${values.output}`)
  } finally {
    cdp?.close()
    await fetchCdp(port, `/json/close/${encodeURIComponent(target.id)}`)
  }
}

measure().catch(error => { console.error(error.message); process.exitCode = 1 })
