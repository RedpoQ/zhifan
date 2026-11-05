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
  const backend = start('bash', ['scripts/backend-python.sh', 'tests/ai_learning_server.py', String(apiPort)], resolve(frontend, '..'))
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
  const click = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e => e.textContent.trim() === ${JSON.stringify(text)})?.click()`
  async function aiLoop(suffix, environment) {
    const { documentId, unitId } = fixtures[suffix]
    await navigate(`/read/${documentId}/${unitId}`)
    await evaluate(click('a', 'AI 学习任务'))
    await until(() => evaluate("Array.from(document.querySelectorAll('button')).some(e => e.textContent === '生成 AI 学习任务')"), 'AI entry')
    await evaluate(click('button', '生成 AI 学习任务'))
    await until(() => evaluate("document.body.innerText.includes('正在回忆')"), 'validated AI delivery')
    assert.equal(await evaluate("document.body.innerText.includes('冻结参考答案')"), false)
    assert.equal(await evaluate("document.body.innerText.includes('引用原文：')"), false)
    const raw = '  独立原始回答：条件不成立。\n\t保留输入  '
    await evaluate(`(() => { const input = document.querySelector('textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, ${JSON.stringify(raw)}); input.dispatchEvent(new Event('input', { bubbles: true })); })()`)
    await until(() => evaluate("!Array.from(document.querySelectorAll('button')).find(e => e.textContent === '提交回答').disabled"), 'raw input')
    await evaluate(click('button', '提交回答'))
    await until(() => evaluate("document.body.innerText.includes('冻结参考答案')"), 'saved reference')
    assert.equal(await evaluate("document.querySelector('pre').textContent"), raw)
    assert.ok(await evaluate("document.body.innerText.includes('未评价（unknown）')"))
    assert.ok(await evaluate("document.body.innerText.includes('controlled-mock-v1')"))
    assert.equal(await evaluate("document.querySelectorAll('input[type=radio]').length"), 4)
    await evaluate("document.querySelector('input[value=DOES_NOT_MATCH]').click()")
    await evaluate(click('button', '保存自主核对'))
    await until(() => evaluate("document.body.innerText.includes('自主核对已保存')"), 'saved self-check')
    await evaluate(click('a', '查看资料学习历史'))
    await until(() => evaluate("Array.from(document.querySelectorAll('a')).some(e => e.href.includes('/history/') && e.textContent.includes('初次/普通回答'))"), 'history navigation')
    await evaluate("Array.from(document.querySelectorAll('a')).find(e => e.href.includes('/history/') && e.textContent.includes('初次/普通回答')).click()")
    await until(() => evaluate("document.body.innerText.includes('自主核对已保存')"), 'reopened frozen AI record')
    await evaluate(click('button', '再次复习 AI 任务'))
    await until(() => evaluate("document.body.innerText.includes('正在回忆 · 复习再次回答')"), 'AI history reattempt')
    assert.equal(await evaluate("document.body.innerText.includes('冻结参考答案')"), false)
    await evaluate(click('button', '明确跳过'))
    await until(() => evaluate("document.body.innerText.includes('已跳过（不表示错误）')"), 'review skip saved')
    const history = await (await fetch(`${api}/api/documents/${documentId}/history`)).json()
    const repeat = await (await fetch(`${api}/api/documents/${documentId}/history/${history.attempts[0].attemptId}`)).json()
    const original = await (await fetch(`${api}/api/documents/${documentId}/history/${repeat.sourceAttemptId}`)).json()
    assert.notEqual(repeat.attemptId, original.attemptId)
    assert.equal(repeat.instrumentSnapshotId, original.instrumentSnapshotId)
    assert.deepEqual(repeat.generationProvenance, original.generationProvenance)
    assert.deepEqual(repeat.referenceReading, original.referenceReading)
    assert.equal(original.rawAnswer, raw)
    assert.equal(original.selfAssessment, 'DOES_NOT_MATCH')
    assert.equal(repeat.systemEvaluation.result, 'unknown')
    console.log(`PASS Chromium ${environment} ${suffix}: real API AI generation -> raw answer -> frozen reference -> self-check -> history -> original snapshot review`)
  }
  for (const suffix of Object.keys(fixtures)) await aiLoop(suffix, 'browser')
  // Desktop routing branch only: with window.__TAURI__ injected the app must mount the
  // startup gate. Without a real Tauri host the gate cannot reach ready, so the reader/AI
  // route content is NOT_RUN here.
  await call('Page.addScriptToEvaluateOnNewDocument', { source: 'window.__TAURI__ = {}' })
  await call('Page.navigate', { url: `${web}/read/${fixtures.docx.documentId}/${fixtures.docx.unitId}` })
  await until(() => evaluate("document.querySelector('[data-testid=desktop-startup-gate]') !== null"), 'desktop startup gate')
  assert.equal(await evaluate("document.body.innerText.includes('返回启动器')"), false)
  console.log('PASS Chromium desktop gate branch (startup gate mounted, no launcher); native Tauri startup / desktop route content NOT_RUN')
  console.log('Native Tauri startup / Windows E2E / real Provider: NOT_RUN')
} finally {
  socket?.close()
  for (const child of children.reverse()) {
    if (child.exitCode !== null || child.signalCode !== null || child.startError) continue
    await new Promise((done) => { child.once('exit', done); child.kill('SIGTERM') })
  }
  await rm(profile, { recursive: true, force: true })
}
