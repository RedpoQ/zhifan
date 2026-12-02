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
  const click = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)})).find(e => e.textContent.trim() === ${JSON.stringify(text)})?.click()`
  await recallLoop('browser')
  // #278 L2: 无可用模型时，AI 入口仍要给出同一份配置引导，并保留确定性出口。
  await call('Page.navigate', { url: `${web}/recall/${documentId}/${unitId}?mode=ai` })
  await until(() => evaluate("document.body.innerText.includes('主动回忆 · 自主核对')"), 'AI recall route')
  await evaluate(click('button', '获取 AI 学习任务'))
  await until(() => evaluate("document.body.innerText.includes('还没有可用的模型') || document.body.innerText.includes('还没有选择')"), 'model guidance on the AI entry')
  assert.ok(
    await evaluate("Array.from(document.querySelectorAll('a')).some(a => a.textContent.includes('直接从资料开始回忆') && !a.href.includes('mode=ai'))"),
    'AI 入口在缺模型时必须保留确定性出口',
  )
  assert.equal(
    await evaluate("document.body.innerText.includes('任务请求失败')"),
    false,
    '缺模型不能被渲染成任务请求失败',
  )
  console.log('PASS Chromium AI entry without a provider: same model guidance, deterministic exit present, no generic failure')
  await call('Page.navigate', { url: `${web}/analysis/${documentId}` })
  await until(() => evaluate("Array.from(document.querySelectorAll('a')).some(a => a.textContent.trim() === '阅读完整正文')"), 'map reading entry')
  await evaluate(click('a', '阅读完整正文'))
  await until(() => evaluate("document.body.innerText.includes('持久化正文（非规则摘要）')"), 'map -> reader')
  await evaluate(click('a', '旧版训练（兼容入口）'))
  await until(() => evaluate("Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === '跳过本题')"), 'reader -> workbench')
  assert.equal(await evaluate('location.pathname'), `/study/${documentId}`)
  await evaluate(click('button', '跳过本题'))
  await until(() => evaluate("Array.from(document.querySelectorAll('button')).some(b => b.textContent.trim() === '查看原文依据')"), 'saved question feedback')
  await evaluate(click('button', '查看原文依据'))
  await until(() => evaluate("document.body.innerText.includes('持久化正文（非规则摘要）')"), 'question evidence -> reader')
  assert.equal(await evaluate('location.pathname'), `/read/${documentId}/${unitId}`)
  assert.ok(await evaluate("new URLSearchParams(location.search).has('chunkId')"))
  console.log('PASS Chromium map -> reader -> workbench -> saved question evidence -> exact reader')
  async function recallLoop(environment) {
    // 一条主线（#278）：页面标题只有一个，不再有「基础学习 · 无需 AI」这种并列
    // 模式徽标。入口直接导航到该路由；导航链接本身由 ReadingPage 的单测与集成
    // 测试覆盖，这里要验证的是回忆页自己。
    await call('Page.navigate', { url: `${web}/recall/${documentId}/${unitId}` })
    await until(() => evaluate("document.body.innerText.includes('主动回忆 · 自主核对')"), 'recall route')
    assert.equal(
      await evaluate("document.body.innerText.includes('基础学习') || document.body.innerText.includes('无需 AI')"),
      false,
      '回忆页不应再把无模型路径表述为并列的学习模式',
    )
    assert.ok(
      await evaluate("Array.from(document.querySelectorAll('a')).some(a => a.href.includes('mode=ai') && a.textContent.includes('让 AI 出这道题'))"),
      '确定性页面必须给出通向 AI 出题的动作',
    )
    await evaluate(click('button', '开始回忆'))
    await until(() => evaluate("document.body.innerText.includes('正在回忆')"), 'grounded recall delivery')
    assert.equal(await evaluate("document.body.innerText.includes('冻结参考内容与来源')"), false)
    assert.equal(await evaluate("document.body.innerText.includes('lesson_chart.png')"), false)
    const raw = '  字典查找失败时不会抛出 KeyError。\n\t原始输入  '
    await evaluate(`(() => { const input = document.querySelector('textarea'); Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set.call(input, ${JSON.stringify(raw)}); input.dispatchEvent(new Event('input', { bubbles: true })); })()`)
    await until(() => evaluate("!Array.from(document.querySelectorAll('button')).find(e => e.textContent === '提交回答').disabled"), 'answer input')
    await evaluate(click('button', '提交回答'))
    await until(() => evaluate("document.body.innerText.includes('已提交，等待自主核对')"), 'persisted answer')
    assert.equal(await evaluate("document.querySelector('pre').textContent"), raw)
    assert.ok(await evaluate("document.body.innerText.includes('未评价（unknown）')"))
    assert.ok(await evaluate("document.body.innerText.includes('冻结参考内容与来源')"))
    await evaluate("document.querySelector('input[value=PARTIALLY_MATCHES]').click()")
    await evaluate(click('button', '保存自主核对'))
    await until(() => evaluate("document.body.innerText.includes('自主核对已保存')"), 'saved self-check')
    await evaluate(click('a', '查看资料学习历史'))
    await until(() => evaluate("Array.from(document.querySelectorAll('a')).some(e => e.href.includes('/history/') && e.textContent.includes('初次/普通回答'))"), 'readonly history')
    await evaluate("Array.from(document.querySelectorAll('a')).find(e => e.href.includes('/history/') && e.textContent.includes('初次/普通回答')).click()")
    await until(() => evaluate("document.body.innerText.includes('自主核对已保存')"), 'reopened record')
    assert.ok(await evaluate("document.querySelector('input[value=PARTIALLY_MATCHES]').checked"))
    await evaluate("document.querySelector('input[value=UNSURE]').click()")
    await evaluate(click('button', '保存自主核对'))
    await until(() => evaluate("document.querySelectorAll('ol li').length === 2"), 'append-only self-check revision')
    await evaluate(click('button', '再次主动回忆'))
    await until(() => evaluate("document.body.innerText.includes('正在回忆 · 复习再次回答')"), 'frozen reattempt')
    assert.equal(await evaluate("document.body.innerText.includes('冻结参考内容与来源')"), false)
    await evaluate(click('button', '明确跳过'))
    await until(() => evaluate("document.body.innerText.includes('已跳过（不表示错误）')"), 'explicit skip')
    const history = await (await fetch(`${api}/api/documents/${documentId}/history`)).json()
    const repeat = await (await fetch(`${api}/api/documents/${documentId}/history/${history.attempts[0].attemptId}`)).json()
    const original = await (await fetch(`${api}/api/documents/${documentId}/history/${repeat.sourceAttemptId}`)).json()
    assert.notEqual(repeat.attemptId, original.attemptId)
    assert.equal(repeat.instrumentSnapshotId, original.instrumentSnapshotId)
    assert.deepEqual(repeat.referenceReading, original.referenceReading)
    assert.equal(original.rawAnswer, raw)
    assert.equal(original.selfAssessments.length, 2)
    assert.equal(repeat.systemEvaluation.result, 'unknown')
    console.log(`PASS Chromium ${environment}: reader -> recall -> raw answer -> reference -> self-check revision -> history -> frozen review skip`)
  }
  // This exercises the real desktop routing branch (DesktopPage -> AppStartupGate), NOT
  // native Tauri IPC/startup: without a Tauri host the gate can only reach its error view,
  // so route content is not asserted here.
  await call('Page.addScriptToEvaluateOnNewDocument', { source: 'window.__TAURI__ = {}' })
  await call('Page.navigate', { url: `${web}/read/${documentId}/${unitId}` })
  await until(() => evaluate("document.querySelector('[data-testid=desktop-startup-gate]') !== null"), 'desktop startup gate')
  assert.equal(await evaluate("document.body.innerText.includes('返回启动器')"), false)
  console.log('PASS Chromium desktop gate branch (startup gate mounted, no launcher); native Tauri startup / desktop route content NOT_RUN')
} finally {
  socket?.close()
  for (const child of children.reverse()) {
    if (child.exitCode !== null || child.signalCode !== null || child.startError) continue
    await new Promise((done) => { child.once('exit', done); child.kill('SIGTERM') })
  }
  await rm(profile, { recursive: true, force: true })
}
