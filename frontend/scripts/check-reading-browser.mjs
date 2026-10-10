// Optional Linux browser check: Node's built-in WebSocket + installed Chromium.
// No package download, AI call, user profile or user learning database.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const children = []
const profile = await mkdtemp(resolve(tmpdir(), 'zhifan-reading-chromium-'))
let socket
function start(command, args, cwd, env = process.env) {
  const child = spawn(command, args, { cwd, env, stdio: ['ignore', 'pipe', 'pipe'] })
  child.output = ''
  child.stdout.on('data', (data) => { child.output += data })
  child.stderr.on('data', (data) => { child.output += data })
  child.on('error', (error) => { child.startError = error })
  children.push(child)
  return child
}
async function until(check, label) {
  for (let i = 0; i < 300; i++) {
    for (const child of children) {
      if (child.startError || child.exitCode !== null || child.signalCode !== null) throw new Error(`${label}: ${child.startError ?? child.output}`)
    }
    const value = await check()
    if (value) return value
    await new Promise((done) => setTimeout(done, 100))
  }
  throw new Error(`Timed out: ${label}`)
}
async function freePort() {
  const server = createServer()
  await new Promise((done) => server.listen(0, '127.0.0.1', done))
  const port = server.address().port
  await new Promise((done) => server.close(done))
  return port
}
async function healthy(url) { try { return (await fetch(url)).ok } catch { return false } }

try {
  const apiPort = await freePort()
  const api = `http://127.0.0.1:${apiPort}`
  const backend = start('bash', ['scripts/backend-python.sh', 'tests/reading_server.py', String(apiPort), '--fixtures'], resolve(frontend, '..'))
  await until(() => healthy(`${api}/health`), 'canonical isolated backend')
  const manifest = backend.output.split('\n').find((line) => line.startsWith('READING_FIXTURES='))
  assert.ok(manifest, backend.output)
  const fixtures = JSON.parse(manifest.slice('READING_FIXTURES='.length))
  // Use an existing allowed CORS origin. --strictPort fails safely if occupied;
  // never stop a user's dev server or broaden production CORS for a test.
  const webPort = 5173
  const web = `http://127.0.0.1:${webPort}`
  start(process.execPath, ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'], frontend, { ...process.env, VITE_API_BASE_URL: api })
  await until(() => healthy(web), 'Vite frontend')
  const chrome = start(process.env.CHROMIUM_BIN || 'chromium', ['--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check', '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'], frontend)
  const endpoint = await until(() => chrome.output.match(/DevTools listening on (ws:\/\/[^\s]+)/)?.[1], 'Chromium DevTools')
  const tabs = await (await fetch(`http://${new URL(endpoint).host}/json/list`)).json()
  socket = new WebSocket(tabs.find((tab) => tab.type === 'page').webSocketDebuggerUrl)
  await new Promise((done, reject) => { socket.onopen = done; socket.onerror = reject })
  let counter = 0
  const pending = new Map()
  socket.onmessage = ({ data }) => {
    const message = JSON.parse(data)
    if (pending.has(message.id)) {
      const { done, reject, timer } = pending.get(message.id)
      clearTimeout(timer)
      pending.delete(message.id)
      if (message.error) reject(new Error(JSON.stringify(message.error)))
      else done(message.result)
    }
  }
  function call(method, params = {}) {
    return new Promise((done, reject) => {
      const id = ++counter
      const timer = setTimeout(() => { pending.delete(id); reject(new Error(`DevTools timeout: ${method}`)) }, 10000)
      pending.set(id, { done, reject, timer })
      socket.send(JSON.stringify({ id, method, params }))
    })
  }
  async function evaluate(expression) {
    const result = await call('Runtime.evaluate', { expression, returnByValue: true })
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails))
    return result.result.value
  }
  async function navigate(path) {
    await call('Page.navigate', { url: web + path })
    try {
      await until(() => evaluate("document.body?.innerText.includes('持久化正文（非规则摘要）')"), path)
    } catch (error) {
      throw new Error(`${error.message}\nBrowser text: ${await evaluate('document.body?.innerText')}`)
    }
  }
  await call('Page.enable')
  for (const [suffix, fixture] of Object.entries(fixtures)) {
    const { documentId, unitId, chunkId } = fixture
    const body = await (await fetch(`${api}/api/documents/${documentId}/learning-units/${unitId}/reading`)).json()
    await navigate(`/read/${documentId}/${unitId}?chunkId=${encodeURIComponent(chunkId)}`)
    assert.equal(await evaluate("Array.from(document.querySelectorAll('pre'), p => p.textContent).join('\\n')"), body.blocks.map((block) => block.text).join('\n'))
    assert.ok(await evaluate(`!!document.getElementById(${JSON.stringify(`chunk-${chunkId}`)})`))
    if (suffix === 'pdf' || suffix === 'pptx') {
      const prefix = suffix === 'pdf' ? 'PDF 页' : '幻灯片'
      for (const number of [1, 2]) assert.ok(await evaluate(`Array.from(document.querySelectorAll('h3')).some(e => e.textContent === ${JSON.stringify(`${prefix} ${number}`)})`))
      assert.ok(await evaluate("document.body.innerText.includes('不是精确字符引用')"))
    } else {
      assert.ok(await evaluate(`document.body.innerText.includes(${JSON.stringify(suffix === 'md' ? 'Markdown 行' : 'DOCX 正文块')})`))
    }
    console.log(`PASS Chromium ${suffix}: complete body, exact chunk target, source labels`)
  }
  const { documentId, unitId } = fixtures.docx
  await call('Page.navigate', { url: `${web}/analysis/${documentId}` })
  const click = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e => e.textContent.trim() === ${JSON.stringify(text)})?.click()`
  await until(() => evaluate("Array.from(document.querySelectorAll('a')).some(a => a.textContent.trim() === '阅读完整正文')"), 'map reading entry')
  await evaluate(click('a', '阅读完整正文'))
  await until(() => evaluate("document.body.innerText.includes('持久化正文（非规则摘要）')"), 'map -> reader')
  await evaluate(click('a', '返回学习工作台 · 继续主动回忆'))
  await until(() => evaluate("Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === '跳过本题')"), 'reader -> workbench')
  assert.equal(await evaluate('location.pathname'), `/study/${documentId}`)
  await evaluate(click('button', '跳过本题'))
  await until(() => evaluate("Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === '查看原文依据')"), 'saved question feedback')
  await evaluate(click('button', '查看原文依据'))
  await until(() => evaluate("document.body.innerText.includes('持久化正文（非规则摘要）')"), 'question evidence -> reader')
  assert.equal(await evaluate('location.pathname'), `/read/${documentId}/${unitId}`)
  assert.ok(await evaluate("new URLSearchParams(location.search).has('chunkId')"))
  console.log('PASS Chromium map -> reader -> workbench -> saved question evidence -> exact reader')
  // This tests the real desktop routing branch, NOT native Tauri IPC/startup.
  await call('Page.addScriptToEvaluateOnNewDocument', { source: 'window.__TAURI__ = {}' })
  await navigate(`/read/${documentId}/${unitId}`)
  assert.ok(await evaluate("document.body.innerText.includes('返回启动器')"))
  console.log('PASS Chromium desktop route branch; native Tauri window NOT_RUN')
} finally {
  socket?.close()
  for (const child of children.reverse()) {
    if (child.exitCode !== null || child.signalCode !== null || child.startError) continue
    await new Promise((done) => { child.once('exit', done); child.kill('SIGTERM') })
  }
  await rm(profile, { recursive: true, force: true })
}
