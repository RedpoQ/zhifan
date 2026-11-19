// R1-005 阶段 1 页面验收：弱点列表 + 旧复习任务深链只读。
//
// 用 Node 内置 WebSocket + 已装 Chromium（不下载 Playwright 浏览器、不装新依赖）。
// 后端用本脚本内的 mock server：它只证明"前端读哪条 API、渲染什么状态"，
// 真实落库行为由 scripts/verify-r1005-retirement.sh（隔离库 + 真实后端）覆盖。
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const children = []
const profile = await mkdtemp(resolve(tmpdir(), 'zhifan-r1005-chromium-'))
const requested = []
let socket

const DOC = 'doc-r1005'
const WEAKNESS = {
  id: 'weakness-1',
  documentId: DOC,
  learningUnitId: 'lu-1',
  questionId: 'question-1',
  attemptId: 'attempt-1',
  concept: '主动回忆的适用条件',
  missingPoint: '没有说明先遮住材料',
  errorReason: '把复述当成了回忆',
  sourceRefs: [{ page: 1, excerpt: '主动回忆要求先遮住材料。', chunkId: 'chunk-1' }],
  reviewStatus: 'pending',
}
const LEGACY_TASK = {
  id: 'task-legacy',
  weaknessItemId: 'weakness-1',
  documentId: DOC,
  learningUnitId: 'lu-1',
  learningUnitTitle: '主动回忆',
  questionId: 'question-1',
  questionStem: '什么是主动回忆？',
  sourceAttemptId: 'attempt-1',
  actionType: 'review_learning_unit',
  status: 'awaiting_validation',
  concept: '主动回忆的适用条件',
  missingPoint: '没有说明先遮住材料',
  errorReason: '把复述当成了回忆',
  sourceRefs: [{ page: 1, excerpt: '主动回忆要求先遮住材料。', chunkId: 'chunk-1' }],
  createdAt: '2026-11-01T00:00:00Z',
  startedAt: '2026-11-01T00:00:00Z',
  actionCompletedAt: '2026-11-01T00:00:00Z',
  validationAttemptId: null,
  validationCount: 0,
  validationResult: null,
  validatedAt: null,
  validationFeedback: null,
}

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
      if (child.startError || child.exitCode !== null || child.signalCode !== null) {
        throw new Error(`${label}: ${child.startError ?? child.output}`)
      }
    }
    const value = await check()
    if (value) return value
    await new Promise((done) => setTimeout(done, 100))
  }
  throw new Error(`Timed out: ${label}`)
}
async function freePort() {
  const server = createNetServer()
  await new Promise((done) => server.listen(0, '127.0.0.1', done))
  const port = server.address().port
  await new Promise((done) => server.close(done))
  return port
}
async function healthy(url) { try { return (await fetch(url)).ok } catch { return false } }

function mockApi() {
  const routes = {
    [`/api/documents/${DOC}`]: {
      id: DOC, title: '主动回忆教程', fileName: 'recall.md', pageCount: 1,
      chunkCount: 1, status: 'ready', createdAt: '2026-11-01T00:00:00Z',
    },
    [`/api/documents/${DOC}/weakness-items`]: { documentId: DOC, items: [WEAKNESS], total: 1 },
    [`/api/documents/${DOC}/review-tasks`]: { documentId: DOC, tasks: [], total: 0 },
    [`/api/review-tasks/${LEGACY_TASK.id}`]: LEGACY_TASK,
    [`/api/weakness-items/${WEAKNESS.id}`]: WEAKNESS,
  }
  return createServer((request, response) => {
    const path = new URL(request.url, 'http://127.0.0.1').pathname
    requested.push(path)
    response.setHeader('Access-Control-Allow-Origin', '*')
    response.setHeader('Access-Control-Allow-Headers', '*')
    if (request.method === 'OPTIONS') { response.writeHead(204).end(); return }
    const body = routes[path]
    if (!body) { response.writeHead(404, { 'content-type': 'application/json' }).end('{"detail":"not found"}'); return }
    response.writeHead(200, { 'content-type': 'application/json' }).end(JSON.stringify(body))
  })
}

try {
  const apiPort = await freePort()
  const api = `http://127.0.0.1:${apiPort}`
  const mock = mockApi()
  await new Promise((done) => mock.listen(apiPort, '127.0.0.1', done))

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
  async function navigate(path, ready, label) {
    await call('Page.navigate', { url: web + path })
    try {
      await until(() => evaluate(ready), label ?? path)
    } catch (error) {
      throw new Error(`${error.message}\nBrowser text: ${await evaluate('document.body?.innerText')}`)
    }
  }
  const q = (selector) => `document.querySelector(${JSON.stringify(selector)})`
  const clickByText = (selector, text) =>
    `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e => e.textContent.trim() === ${JSON.stringify(text)})?.click()`

  await call('Page.enable')

  // 1) 弱点页读 weakness-items，不读 review-tasks
  requested.length = 0
  await navigate(`/weakness/document/${DOC}`, `${q('[data-weakness-list-status="ready"]')}`, 'weakness list')
  assert.ok(requested.some((path) => path === `/api/documents/${DOC}/weakness-items`), `expected weakness-items read, got ${requested.join(', ')}`)
  assert.ok(!requested.some((path) => path === `/api/documents/${DOC}/review-tasks`), `must not read review-tasks: ${requested.join(', ')}`)
  assert.equal(await evaluate(`document.querySelectorAll('[data-weakness-review-status]').length`), 1)
  assert.ok(await evaluate(`document.body.innerText.includes('主动回忆的适用条件')`))
  assert.ok(await evaluate(`document.body.innerText.includes('弱点')`))
  assert.ok(!(await evaluate(`!!document.querySelector('[data-review-task-status]')`)), 'no review-task status hooks on the weakness list')
  assert.ok(!(await evaluate(`document.body.innerText.includes('复习队列')`)))
  console.log('PASS 弱点页：读 weakness-items、不读 review-tasks、无任务状态钩子')

  // 2) 回看不带 reviewTaskId
  await evaluate(clickByText('button', '回看对应单元'))
  await until(() => evaluate("location.pathname.startsWith('/study/')"), 'navigate to study')
  const search = await evaluate('location.search')
  assert.equal(await evaluate('location.pathname'), `/study/${DOC}`)
  assert.ok(!new URLSearchParams(search).has('reviewTaskId'), `unit read must not carry reviewTaskId: ${search}`)
  console.log('PASS 弱点回看：打开学习单元且不带 reviewTaskId')

  // 3) 旧深链 = 历史只读
  await navigate(`/study/${DOC}?reviewTaskId=${LEGACY_TASK.id}`, `${q('[data-review-view-status="historical"]')}`, 'legacy deep link')
  assert.equal(await evaluate(`${q('[data-review-view-status]')}.dataset.validationStatus`), 'relearning')
  assert.ok(await evaluate(`document.body.innerText.includes('已停止推进')`))
  assert.ok(!(await evaluate(`Array.from(document.querySelectorAll('button')).some(b => b.textContent.includes('完成本次回看'))`)), 'no complete control')
  assert.ok(!(await evaluate(`Array.from(document.querySelectorAll('button')).some(b => b.textContent.includes('提交验证'))`)), 'no validation submit')
  assert.ok(!(await evaluate(`!!document.querySelector('input[aria-label="验证答案"], textarea[aria-label="验证答案"]')`)), 'no validation input')
  assert.ok(await evaluate(`Array.from(document.querySelectorAll('a')).some(a => a.textContent.trim() === '返回弱点')`))
  console.log('PASS 旧深链：历史只读，无完成/验证控件，有返回弱点')

  // 4) 弱点详情：无历史任务时为正常态
  await navigate(`/weakness/detail/${WEAKNESS.id}`, "document.body.innerText.includes('历史复习任务')", 'weakness detail')
  assert.ok(await evaluate(`document.body.innerText.includes('没有历史复习任务')`))
  assert.ok(await evaluate(`document.body.innerText.includes('正常状态')`))
  console.log('PASS 弱点详情：无历史任务显示为正常状态')

  console.log('PASS r1005 页面验收（4 个场景）')
} finally {
  try { socket?.close() } catch {}
  for (const child of children) { try { child.kill('SIGTERM') } catch {} }
  await new Promise((done) => setTimeout(done, 300))
  for (const child of children) { if (child.exitCode === null) { try { child.kill('SIGKILL') } catch {} } }
  await rm(profile, { recursive: true, force: true }).catch(() => {})
}
