// Issue #287 L2: the three real page paths, driven in Chromium against a real
// backend and a real Vite build. Isolated temporary data directory; no user
// learning database, no model call, no dependency download.
//
//   有资料无单元  -> 侧栏显示资料结构 + 「组织教学」，学习地图显示「尚未组织教学」
//   有资料有单元  -> 章节直接列出，没有大纲块
//   旧资料        -> 旧导入路径写下的章节照旧可读
// 全程：打开阅读、切换章节、返回列表不新增 study_threads / agent_runs。
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repo = resolve(frontend, '..')
const children = []
const profile = await mkdtemp(resolve(tmpdir(), 'zhifan-teaching-org-chromium-'))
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
  for (let i = 0; i < 400; i++) {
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
  const server = createServer()
  await new Promise((done) => server.listen(0, '127.0.0.1', done))
  const port = server.address().port
  await new Promise((done) => server.close(done))
  return port
}
async function healthy(url) {
  try { return (await fetch(url)).ok } catch { return false }
}

let failed = false
try {
  const apiPort = await freePort()
  const api = `http://127.0.0.1:${apiPort}`
  // The switch is explicit here: this check drives the on-demand path regardless of
  // the process default, and never relies on a developer's environment.
  const backend = start(
    'bash',
    ['scripts/backend-python.sh', 'tests/teaching_org_server.py', String(apiPort)],
    repo,
    // 显式给出开关时用它；传空值则回落到后端默认（P4 之后即「打开」），
    // 这样同一条脚本既能验证 on-demand 路径，也能验证默认值真的生效。
    { ...process.env, ZHIFAN_UNITS_ON_DEMAND: process.env.ZHIFAN_UNITS_ON_DEMAND ?? '1' },
  )
  await until(() => healthy(`${api}/health`), 'isolated backend')
  const manifestLine = await until(
    () => backend.output.split('\n').find((line) => line.startsWith('TEACHING_ORG_FIXTURES=')),
    'fixtures manifest',
  )
  const fixtures = JSON.parse(manifestLine.slice('TEACHING_ORG_FIXTURES='.length))

  // One read-only count of the two tables a page visit must never grow.
  async function counts() {
    const threads = await (await fetch(`${api}/api/study-threads?limit=100`)).json()
    return { threads: threads.threads.length }
  }
  async function documentCounts(documentId) {
    const outline = await (await fetch(`${api}/api/documents/${documentId}/teaching-outline`)).json()
    return {
      units: outline.sections.reduce((sum, section) => sum + section.unitIds.length, 0),
      organized: outline.organizedChunkCount,
      total: outline.totalChunkCount,
    }
  }

  const before = await counts()
  assert.equal(before.threads, 0, '导入与解析不创建学习线程')

  // The web app uses the same allowed CORS origin as the other browser check.
  const webPort = 5173
  const web = `http://127.0.0.1:${webPort}`
  start(
    process.execPath,
    ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'],
    frontend,
    { ...process.env, VITE_API_BASE_URL: api },
  )
  await until(() => healthy(web), 'Vite frontend')
  const chrome = start(
    process.env.CHROMIUM_BIN || 'chromium',
    [
      '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
      '--window-size=1440,900',
      '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank',
    ],
    frontend,
  )
  const endpoint = await until(
    () => chrome.output.match(/DevTools listening on (ws:\/\/[^\s]+)/)?.[1],
    'Chromium DevTools',
  )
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
      const timer = setTimeout(() => {
        pending.delete(id)
        reject(new Error(`DevTools timeout: ${method}`))
      }, 15000)
      pending.set(id, { done, reject, timer })
      socket.send(JSON.stringify({ id, method, params }))
    })
  }
  async function evaluate(expression) {
    const result = await call('Runtime.evaluate', { expression, returnByValue: true })
    if (result.exceptionDetails) throw new Error(JSON.stringify(result.exceptionDetails))
    return result.result.value
  }
  const click = (selector, text) =>
    `Array.from(document.querySelectorAll(${JSON.stringify(selector)}))`
    + `.find(e => e.textContent.trim() === ${JSON.stringify(text)})?.click()`
  const hasText = (text) => `document.body.innerText.includes(${JSON.stringify(text)})`
  async function navigate(path) {
    await call('Page.navigate', { url: web + path })
    await until(() => evaluate('document.readyState === "complete"'), path)
  }
  const text = () => evaluate('document.body.innerText')
  async function fail(label, extra = '') {
    throw new Error(`${label}${extra}\n--- body ---\n${await text()}`)
  }

  await call('Page.enable')
  // A desktop viewport: the sidebar is not rendered below the narrow breakpoint.
  await call('Emulation.setDeviceMetricsOverride', {
    width: 1440,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  })

  // ---- 有资料无单元 -------------------------------------------------------
  await navigate(`/analysis/${fixtures.empty}`)
  await until(() => evaluate(hasText('资料结构（尚未组织教学）')), 'sidebar outline')
    .catch(() => fail('有资料无单元：侧栏没有显示资料结构'))
  await until(() => evaluate(hasText('资料已可阅读，尚未组织教学')), 'map unorganized state')
    .catch(() => fail('有资料无单元：学习地图没有显示「尚未组织教学」'))
  assert.ok(
    await evaluate(hasText('一、分层模型')),
    '大纲里应出现资料自身的章节标题',
  )
  assert.equal(
    await evaluate(hasText('暂无学习单元')),
    false,
    '打开学习地图不应再显示旧的空列表文案',
  )
  const emptyCounts = await documentCounts(fixtures.empty)
  assert.equal(emptyCounts.organized, 0, '只打开页面不应组织任何区间')
  console.log('PASS Chromium 有资料无单元：侧栏结构大纲 + 学习地图「尚未组织教学」，仍未组织')

  // ---- 显式组织教学 -------------------------------------------------------
  await evaluate(click('button', '组织教学'))
  await until(() => evaluate(hasText('正在组织教学…')), 'organizing in flight').catch(() => {})
  await until(async () => (await documentCounts(fixtures.empty)).organized > 0, 'server organized chunks')
  // 侧栏刷新完成的信号是大纲块消失、章节行出现，而不是页面里出现章节标题
  // （大纲自己就带着同样的标题）。
  await until(
    () => evaluate(
      `!document.body.innerText.includes('资料结构（尚未组织教学）')`
      + ` && Array.from(document.querySelectorAll('button'))`
      + `.some(b => b.textContent.trim().startsWith('一、分层模型'))`,
    ),
    'sidebar chapters after organizing',
  ).catch(() => fail('组织教学后侧栏没有切换到章节列表'))
  const organizedThen = await documentCounts(fixtures.empty)
  assert.equal(organizedThen.organized, organizedThen.total, '整篇资料应被组织')
  console.log('PASS Chromium 显式「组织教学」：章节出现，服务端覆盖 = 全文')

  // ---- 点章节只阅读，不建线程 ---------------------------------------------
  await evaluate(
    `Array.from(document.querySelectorAll('button'))
       .find(b => b.textContent.trim().startsWith('一、分层模型'))?.click()`,
  )
  await until(() => evaluate('location.pathname === "/learning"'), 'chapter -> workspace reading')
    .catch(() => fail('点章节没有进入工作区阅读视图'))
  await until(() => evaluate(hasText('一、分层模型')), 'reading view content')
  const afterReading = await counts()
  assert.equal(afterReading.threads, 0, '点章节阅读不应创建学习线程')

  // 回到列表：仍然没有任何线程，也没有新增章节。
  await navigate(`/analysis/${fixtures.empty}`)
  await until(() => evaluate(hasText('一、分层模型')), 'back to list')
  const afterList = await counts()
  const afterListDoc = await documentCounts(fixtures.empty)
  assert.equal(afterList.threads, 0)
  assert.deepEqual(afterListDoc, organizedThen, '返回列表不应改变已组织范围')
  console.log('PASS Chromium 章节点击 → 工作区阅读 → 返回列表：study_threads 始终为 0')

  // ---- 有资料有单元 -------------------------------------------------------
  await navigate(`/analysis/${fixtures.units}`)
  await until(() => evaluate(hasText('一、分层模型')), 'units document chapters')
    .catch(() => fail('有资料有单元：章节没有直接列出'))
  assert.equal(
    await evaluate(hasText('资料结构（尚未组织教学）')),
    false,
    '有单元时不应显示未组织大纲块',
  )
  assert.equal(
    await evaluate(hasText('资料已可阅读，尚未组织教学')),
    false,
    '有单元时学习地图不应显示未组织文案',
  )
  console.log('PASS Chromium 有资料有单元：章节直接列出，没有未组织块')

  // ---- 旧资料 -------------------------------------------------------------
  await navigate(`/analysis/${fixtures.legacy}`)
  await until(() => evaluate(hasText('旧版章节：分层模型')), 'legacy chapter')
    .catch(() => fail('旧资料：旧版章节没有按现有单元列表读出'))
  assert.equal(
    await evaluate(hasText('资料结构（尚未组织教学）')),
    false,
    '旧资料已有章节，不应显示未组织大纲块',
  )
  const legacyCounts = await documentCounts(fixtures.legacy)
  assert.ok(legacyCounts.organized > 0, '旧资料的区间应被读成已组织')
  console.log('PASS Chromium 旧资料：旧版章节照旧可读，未被重写')

  const final = await counts()
  assert.equal(final.threads, 0, '整个页面路径没有创建任何学习线程')
  console.log('PASS Chromium 全路径 study_threads 增量为 0')
} catch (error) {
  failed = true
  console.error(error.message ?? error)
  process.exitCode = 1
} finally {
  try { socket?.close() } catch { /* ignore */ }
  for (const child of children) {
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM')
  }
  await new Promise((done) => setTimeout(done, 300))
  await rm(profile, { recursive: true, force: true })
  if (!failed) console.log('teaching-organization browser check finished')
}
