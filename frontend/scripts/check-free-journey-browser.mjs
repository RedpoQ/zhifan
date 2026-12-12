// Issue #288 P2 + #153: the free-exploration journey driven through the real page.
//
// 一条无来源线程（今日学习台的快速开始）在同一个工作台里跑完：
//   密封一个判据不可执行的目标 → 仪器被拒 → 界面显示 no_executable_instrument
//   → 换一个可执行的目标 → 生成一件真实仪器 → 对、错各作答一次
//   → 读回证据账本（supporting + counter）与 claim profile
//
// 线程记住的是它最后密封的那个版本（#153），所以上面这个顺序让「有作答的版本」
// 就是线程的绑定：重启后从 /threads 点回同一线程、只切「2. 巩固测验」，就能回到
// 那个版本并读回同一批 Attempt，URL 里没有预先拼进去的 objective 参数。同一线程
// 更早密封的那个版本只剩显式链接可读，本脚本也会验它。
//
// 全程断言 `documents`、`learning_units`、`provider_calls` 增量为 0：没有造假资料，
// 也没有调用模型。计数一律经公开 HTTP 读，不打开数据库。
//
// 隔离：本次运行自己起后端（临时数据目录 + 临时 HOME）与 Vite，Chromium 用一次性
// profile；端口取空闲端口，Vite 用后端 CORS 允许的 4173/5174，绝不占用
// 8010 / 5173 / 3199。
import assert from 'node:assert/strict'
import { spawn, execFileSync } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readdir, rm, writeFile } from 'node:fs/promises'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontend = resolve(dirname(fileURLToPath(import.meta.url)), '..')

/**
 * 这次证据属于哪个提交：只看“PASS”无法确认它跑在哪个候选上。读不到 git 时
 * 写 unknown，不隐造一个 SHA。
 */
function candidateIdentity() {
  const read = (args) => {
    try {
      return execFileSync('git', args, {
        cwd: frontend,
        encoding: 'utf8',
        stdio: ['ignore', 'pipe', 'ignore'],
      }).trim()
    } catch {
      return null
    }
  }
  const dirty = read(['status', '--porcelain'])
  return {
    candidateSha: read(['rev-parse', 'HEAD']) ?? 'unknown',
    candidateTree: read(['rev-parse', 'HEAD^{tree}']) ?? 'unknown',
    // HEAD 不等于这次跑的就是它：有未提交改动时必须能看出来，读不到 git 时也更保守。
    candidateDirty: dirty === null || dirty.length > 0,
  }
}
const repo = resolve(frontend, '..')
const children = []
// 每个浏览器会话一个临时 profile：新会话不能继承上一个会话的 localStorage。
const chromiumProfiles = []
// 数据目录留在 worktree 的 .logs/test-data/ 下：失败时可以按打印的路径取证，
// 不去碰仓库的 data/（TEST_GATE「Standalone integration servers」）。
await mkdir(resolve(repo, '.logs/test-data'), { recursive: true })
const scratch = await mkdtemp(resolve(repo, '.logs/test-data/free-journey-'))
const dataDir = resolve(scratch, 'data')
const homeDir = resolve(scratch, 'home')
// 重启恢复的证据写在 .logs/ 下的独立目录，不随 scratch 清理，可按交付 SHA 复用。
const evidence = resolve(repo, '.logs/free-journey', new Date().toISOString().replace(/[:.]/g, '-'))
await mkdir(evidence, { recursive: true })
let socket
let counter = 0
const pending = new Map()

// 判据文本是冻结的：正确作答逐字复制它，错误作答与它无关。
const FROZEN_TEXT = '三个必要条件：定义域、对应法则、值域。'
const WRONG_TEXT = '这是与冻结判据无关的一句话。'
// 已经在使用的浏览器检查占着这个允许的 CORS 来源：本脚本挑空闲的一个。
// 回退必须是后端 `allow_origins` 里真实存在的来源（5174），不能顺手写成 4174：
// 那不在允许列表里，浏览器会把每个 `/api` 响应按跨源拦掉，驱动只会停在
// 「Timed out: thread route」，看起来像应用坏了。5173 保留给人工验收。
const WEB_PORT_CANDIDATES = [4173, 5174]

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
      // 已按计划停掉的子进程（后端重启、换浏览器会话）不再是启动失败。
      if (child.retired) continue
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
async function portIsFree(port) {
  const server = createServer()
  try {
    await new Promise((done, reject) => {
      server.once('error', reject)
      server.listen(port, '127.0.0.1', done)
    })
    return true
  } catch {
    return false
  } finally {
    await new Promise((done) => server.close(done))
  }
}
/** 连续两次读到同一个值时认为界面这一屏稳定了：点击不会落进渲染空档。 */
async function waitUntilStable(evaluate, expression, label, stable = 2) {
  let previous = null
  let seen = 0
  await until(async () => {
    const value = await evaluate(expression)
    seen = value !== null && value === previous ? seen + 1 : 0
    previous = value
    return seen >= stable
  }, label)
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

/**
 * Chromium 的解析顺序：显式 `CHROMIUM_BIN` → PATH 上的常见名字 → 已安装的
 * Playwright 缓存。不下载任何东西；找不到时报错并指明设置 `CHROMIUM_BIN`。
 */
async function resolveChromium() {
  if (process.env.CHROMIUM_BIN) return process.env.CHROMIUM_BIN
  const pathEntries = (process.env.PATH ?? '').split(':').filter(Boolean)
  for (const name of ['chromium', 'chromium-browser', 'google-chrome', 'google-chrome-stable']) {
    for (const entry of pathEntries) {
      const candidate = resolve(entry, name)
      if (existsSync(candidate)) return candidate
    }
  }
  const cache = resolve(process.env.HOME ?? '', '.cache', 'ms-playwright')
  if (existsSync(cache)) {
    for (const entry of await readdir(cache)) {
      if (!entry.startsWith('chromium-')) continue
      for (const relative of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const candidate = resolve(cache, entry, relative)
        if (existsSync(candidate)) return candidate
      }
    }
  }
  throw new Error('找不到 Chromium：设置 CHROMIUM_BIN 指向可执行文件')
}

let failed = false
try {
  await mkdir(dataDir, { recursive: true })
  await mkdir(homeDir, { recursive: true })
  const apiPort = await freePort()
  const api = `http://127.0.0.1:${apiPort}`

  // 真实后端，真实数据目录，但没有 Provider 凭据：这条旅程不需要模型。
  const backendEnv = { ...process.env }
  for (const key of [
    'ZHIFAN_DESKTOP_MODE', 'ZHIFAN_DSH_BIN', 'ZHIFAN_MCP_CONFIG',
    'DEEPSEEK_API_KEY', 'DEEPSEEK_BASE_URL', 'DEEPSEEK_MODEL',
    'ZHIFAN_LLM_API_KEY', 'ZHIFAN_LLM_BASE_URL', 'ZHIFAN_LLM_MODEL', 'OPENAI_API_KEY',
  ]) {
    delete backendEnv[key]
  }
  let backend = null
  /** 启动本次旅程的后端：同一隔离数据根、同一端口，重启时只换进程。 */
  async function startBackend(label) {
    backend = start(
      'bash',
      ['scripts/backend-python.sh', '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', String(apiPort), '--log-level', 'warning'],
      repo,
      {
        ...backendEnv,
        HOME: homeDir,
        ZHIFAN_IPC_DATA_DIR: dataDir,
        ZHIFAN_LLM_ENABLED: '0',
      },
    )
    await until(() => healthy(`${api}/health`), label)
    return backend
  }
  /** 停掉后端进程，等端口真正空出来，再用同一个数据根起一个新进程。 */
  async function restartBackend() {
    const previous = backend
    previous.retired = true
    previous.kill('SIGTERM')
    await until(
      () => previous.exitCode !== null || previous.signalCode !== null,
      'backend stopped',
    )
    await until(() => portIsFree(apiPort), 'backend port released')
    return startBackend('restarted backend')
  }
  await startBackend('isolated backend')

  // --- 公开 HTTP 读计数（不读库）-----------------------------------------
  async function readCounts() {
    const documents = await objectiveApi('/api/documents')
    // 学习单元的读路径按资料分区：没有资料时一定没有单元（FK）。
    let learningUnits = 0
    for (const document of documents.documents) {
      const units = await objectiveApi(`/api/documents/${document.id}/learning-units`)
      learningUnits += units.units.length
    }
    // `provider_calls` 的公开读是用量报告：三档调用数相加就是调用条数。
    const usage = await objectiveApi('/api/agent/usage/daily')
    const providerCalls =
      Number(usage.totals.measuredCalls ?? 0) +
      Number(usage.totals.unknownCalls ?? 0) +
      Number(usage.totals.partialCalls ?? 0)
    const threads = await objectiveApi('/api/study-threads?limit=100')
    return {
      documents: documents.total,
      learningUnits,
      providerCalls,
      threads: threads.threads.length,
    }
  }
  const before = await readCounts()
  assert.deepEqual(
    { documents: before.documents, learningUnits: before.learningUnits, providerCalls: before.providerCalls },
    { documents: 0, learningUnits: 0, providerCalls: 0 },
    '起手应是一个空的隔离数据目录',
  )

  // --- Vite 与 Chromium ---------------------------------------------------
  let webPort = null
  for (const candidate of WEB_PORT_CANDIDATES) {
    if (await portIsFree(candidate)) {
      webPort = candidate
      break
    }
  }
  assert.ok(webPort, `没有空闲的允许来源端口（${WEB_PORT_CANDIDATES.join(' / ')}）`)
  const web = `http://127.0.0.1:${webPort}`
  start(
    process.execPath,
    ['node_modules/vite/bin/vite.js', '--host', '127.0.0.1', '--port', String(webPort), '--strictPort'],
    frontend,
    { ...process.env, VITE_API_BASE_URL: api },
  )
  await until(() => healthy(web), 'Vite frontend')

  /**
   * 起一个浏览器会话：新临时 profile + 新 Chromium 进程，然后把 CDP 连接交给
   * call / evaluate。重启恢复要求这一步是真正的第二个会话，不能沿用上一个页面。
   */
  async function openBrowserSession(label) {
    const profileDir = await mkdtemp(resolve(tmpdir(), 'zhifan-free-journey-chromium-'))
    chromiumProfiles.push(profileDir)
    const chrome = start(
      await resolveChromium(),
      [
        '--headless', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
        '--window-size=1440,900',
        '--remote-debugging-port=0', `--user-data-dir=${profileDir}`, 'about:blank',
      ],
      frontend,
    )
    const endpoint = await until(
      () => chrome.output.match(/DevTools listening on (ws:\/\/[^\s]+)/)?.[1],
      `${label} DevTools`,
    )
    const tabs = await (await fetch(`http://${new URL(endpoint).host}/json/list`)).json()
    socket = new WebSocket(tabs.find((tab) => tab.type === 'page').webSocketDebuggerUrl)
    await new Promise((done, reject) => { socket.onopen = done; socket.onerror = reject })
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
    await call('Page.enable')
    await call('Emulation.setDeviceMetricsOverride', {
      width: 1440,
      height: 900,
      deviceScaleFactor: 1,
      mobile: false,
    })
    return chrome
  }
  /** 先断 CDP，再停进程：不留没人接收的待办消息。 */
  async function closeBrowserSession(chrome) {
    if (socket) {
      try { socket.close() } catch { /* ignore */ }
      socket = null
    }
    for (const { timer } of pending.values()) clearTimeout(timer)
    pending.clear()
    if (!chrome || chrome.exitCode !== null || chrome.signalCode !== null) return
    chrome.retired = true
    chrome.kill('SIGTERM')
    await until(
      () => chrome.exitCode !== null || chrome.signalCode !== null,
      'Chromium exit',
    )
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
  const hasText = (text) => `document.body.innerText.includes(${JSON.stringify(text)})`
  const clickTestId = (testId) => `(() => {
    const el = document.querySelector('[data-testid=${JSON.stringify(testId)}]')
    if (!el) return false
    el.click()
    return true
  })()`
  // React 受控输入：写原生 setter 再派发 input 事件，否则值不会进 state。
  const setValue = (selector, value) => `(() => {
    const el = document.querySelector(${JSON.stringify(selector)})
    if (!el) return false
    const proto = el instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype
    Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, ${JSON.stringify(value)})
    el.dispatchEvent(new Event('input', { bubbles: true }))
    return true
  })()`
  async function navigate(url) {
    await call('Page.navigate', { url })
    await until(() => evaluate('document.readyState === "complete"'), url)
  }
  const bodyText = () => evaluate('document.body.innerText')
  async function fail(label) {
    throw new Error(`${label}\n--- body ---\n${await bodyText()}`)
  }
  /**
   * 公开 HTTP 读取。本地库是单写库（没有 WAL）：写入期间的读可能短暂失败，
   * 所以 5xx / 连接失败按「下一轮再读」处理；4xx 是真实结论，立刻失败，
   * 不然会掩盖取错的版本 ID。
   */
  async function objectiveApi(path) {
    let lastError = null
    for (let i = 0; i < 40; i++) {
      let response = null
      try {
        response = await fetch(`${api}${path}`)
      } catch (error) {
        lastError = error
      }
      if (response) {
        if (response.ok) return response.json()
        const text = await response.text()
        const error = new Error(`${path} -> ${response.status} ${text}`)
        if (response.status < 500) throw error
        lastError = error
      }
      await new Promise((done) => setTimeout(done, 100))
    }
    throw lastError
  }

  const firstBrowser = await openBrowserSession('first browser session')

  // --- 提问：今日学习台快速开始（无来源线程）-------------------------------
  await navigate(`${web}/`)
  await until(() => evaluate('Boolean(document.querySelector("#today-topic-input"))'), 'today desk')
    .catch(() => fail('今日学习台没有渲染快速开始输入框'))
  await evaluate(setValue('#today-topic-input', '函数为什么需要定义域？'))
  await evaluate(
    `Array.from(document.querySelectorAll('button')).find(b => b.textContent.trim() === '开始学习')?.click() ?? false`,
  )
  const threadPath = await until(
    () => evaluate('location.pathname.startsWith("/threads/") ? location.pathname : ""'),
    'thread route',
  )
  const threadId = threadPath.split('/').pop()
  const bundle = await objectiveApi(`/api/study-threads/${threadId}`)
  assert.equal(bundle.sourceState.status, 'none', '快速开始的线程应当没有来源资料')
  assert.equal(bundle.thread.sourceRef, null, '无来源线程的 sourceRef 必须是 null')
  console.log(`PASS 提问 → 无来源线程 ${threadId}（sourceRef: null，sourceState: none）`)

  // --- 能力目标区在同一个工作台里 ----------------------------------------
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="workbench-view-quiz"]\'))'),
    'workbench view bar',
  ).catch(() => fail('线程页没有渲染工作台视图切换'))
  assert.equal(await evaluate(clickTestId('workbench-view-quiz')), true, '找不到「2. 巩固测验」视图标签')
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="thread-objective-section"]\'))'),
    'objective section',
  ).catch(() => fail('无来源线程的练习视图里没有出现能力目标区'))
  assert.equal(
    await evaluate('location.pathname'),
    threadPath,
    '能力目标区必须在既有线程页里，不是新页面',
  )
  console.log('PASS 能力目标区渲染在既有线程页的「2. 巩固测验」视图内')

  // #303: 无来源线程只有这一个练习入口。按单元的巩固题包永远生成不出来，
  // 它若仍在场就会多出一个只会显示 thread_has_no_source_unit 的入口。
  assert.equal(
    await evaluate("!!document.querySelector('[data-testid=\"practice-pack-needs-source\"]')"),
    true,
    '无来源线程缺少「题包需要资料」的说明',
  )
  assert.equal(
    await evaluate("document.body.innerText.includes('巩固练习')"),
    false,
    '无来源线程不应再渲染按单元的巩固题包',
  )
  assert.equal(
    await evaluate("!!document.querySelector('[data-testid=\"thread-practice-pack\"]')"),
    false,
    '无来源线程不应再挂载题包 pane',
  )
  console.log('PASS 无来源线程只有一个练习入口：能力目标区 + 「题包需要资料」说明，没有题包')

  // --- 判据不可执行：显式的 no_executable_instrument ------------------------
  // 先走拒绝，再换一个可执行的目标作答。线程记住的是它**最后密封**的版本，所以
  // 这里让那次拒绝先发生：重启后回到的正是有作答的那个版本，续学入口才有意义。
  await evaluate(setValue('#objective-action', '回忆并写出'))
  await evaluate(setValue('#objective-content', '函数定义的另外两个必要条件'))
  await evaluate(setValue('#objective-criterion-1', FROZEN_TEXT))
  const addedCriterion = await evaluate(clickTestId('objective-add-criterion'))
  if (!addedCriterion) await fail('找不到「再加一条判据」按钮')
  await until(
    () => evaluate('Boolean(document.querySelector("#objective-criterion-2"))'),
    'second criterion input',
  ).catch(() => fail('加判据后没有第二个判据输入框'))
  await evaluate(setValue('#objective-criterion-2', '另一个与第一条并列的判据。'))
  await evaluate(clickTestId('objective-seal'))
  const refusedVersionId = await until(
    () => evaluate(
      `document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') || ''`,
    ),
    'sealed objective version',
  ).catch(() => fail('密封能力目标后没有读到目标版本'))
  const refusedVersion = await objectiveApi(`/api/objectives/${refusedVersionId}`)
  assert.equal(refusedVersion.grounding.sourceMode, 'no_material', '零素材目标应声明 no_material')
  assert.equal(refusedVersion.freshness.overall, 'not_applicable', '无素材目标没有资料新鲜度')
  await until(
    () => evaluate(`location.search.includes(${JSON.stringify(refusedVersionId)})`),
    'objective id in url',
  ).catch(() => fail('密封后的版本 ID 没有写进 URL'))
  console.log(`PASS 密封能力目标 → 版本 ${refusedVersionId}（no_material，刷新可回读）`)

  await until(
    () => evaluate('!document.body.innerText.includes("正在读取证据…")'),
    'evidence read settled',
  )
  // 界面刚渲染完就点，事件会落在「上一屏还没收尾」的空档里。等这一屏稳定
  // （连续两次读到同一个 instrument 状态）再点，这就是用户真实的节奏。
  await waitUntilStable(
    evaluate,
    `document.querySelector('[data-objective-instrument-status]')?.getAttribute('data-objective-instrument-status') ?? ''`,
    'instrument panel stable',
  )
  assert.equal(
    await evaluate(clickTestId('objective-instrument-generate')),
    true,
    '找不到「生成仪器」按钮',
  )
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="objective-instrument-refusal"]\'))'),
    'instrument refusal',
  ).catch(async () => {
    throw new Error(
      `判据不可执行时界面没有给出拒绝理由（${await evaluate(`JSON.stringify({
        instrument: document.querySelector('[data-objective-instrument-status]')?.getAttribute('data-objective-instrument-status') ?? 'MISSING',
        sections: document.querySelectorAll('[data-testid="thread-objective-section"]').length,
        search: location.search,
      })}`)}）\n--- body ---\n${await bodyText()}`,
    )
  })
  const refusal = await evaluate(
    `(() => {
      const el = document.querySelector('[data-testid="objective-instrument-refusal"]')
      return {
        code: el?.getAttribute('data-objective-instrument-code') ?? null,
        text: el?.innerText ?? '',
      }
    })()`,
  )
  assert.equal(
    refusal.code,
    'no_executable_instrument',
    `拒绝应带着后端的覆盖理由码（实际 ${JSON.stringify(refusal)}）`,
  )
  assert.ok(
    refusal.text.includes('no_executable_instrument') && refusal.text.length > 30,
    `拒绝面板应显示显式理由而不是空白：${refusal.text}`,
  )
  assert.equal(
    await evaluate(hasText('未支持')),
    false,
    '界面不应把不可执行说成「未支持」',
  )
  const refusedProfile = await objectiveApi(`/api/objectives/${refusedVersionId}/claim-profile`)
  assert.deepEqual(
    refusedProfile.coverageReasonCodes,
    ['no_executable_instrument'],
    '读取同一版本时后端也报 no_executable_instrument',
  )
  await until(
    () => evaluate(
      `document.querySelector('[data-testid="objective-claim-conclusion"]')?.getAttribute('data-objective-claim-conclusion') === 'no_instrument'`,
    ),
    'no instrument conclusion',
  ).catch(() => fail('没有仪器的结论没有按后端覆盖理由显示'))
  assert.equal(
    await evaluate(
      `document.querySelector('[data-testid="objective-claim-conclusion"]')?.innerText.includes('no_executable_instrument')`,
    ),
    true,
    '结论行应逐字显示 no_executable_instrument',
  )
  const refusedLedger = await objectiveApi(`/api/objectives/${refusedVersionId}/evidence`)
  assert.equal(refusedLedger.records.length, 0, '被拒的目标版本不应有任何 Attempt')
  console.log('PASS 判据不可执行 → 仪器被拒（no_executable_instrument + 原因），读取同一版本同样如实显示')

  // --- 换一个可执行的目标：真实仪器，对、错各一次 --------------------------
  // 这一版本是线程最后密封的那个，重启后应当由正常入口回到它。
  await evaluate(clickTestId('objective-replace'))
  await until(() => evaluate('Boolean(document.querySelector("#objective-action"))'), 'seal form again')
  assert.equal(
    await evaluate('location.search.includes("objective=")'),
    false,
    '换目标后 URL 里的旧版本 ID 应被移除',
  )
  // 「换一个能力目标」保留上一版填过的判据行（表单不清空），所以这里像用户一样
  // 先删掉多出来的那条，只留一条可执行判据。
  assert.equal(
    await evaluate(`(() => {
      const el = document.querySelector('[aria-label="删除判据文本 2"]')
      if (!el) return false
      el.click()
      return true
    })()`),
    true,
    '找不到「删除判据文本 2」按钮',
  )
  await until(
    () => evaluate('!document.querySelector("#objective-criterion-2")'),
    'second criterion removed',
  ).catch(() => fail('删除判据后第二个判据输入框仍在'))
  await evaluate(setValue('#objective-action', '回忆并写出'))
  await evaluate(setValue('#objective-content', '函数定义的三个必要条件'))
  await evaluate(setValue('#objective-criterion-1', FROZEN_TEXT))
  await evaluate(clickTestId('objective-seal'))
  const answeredVersionId = await until(
    () => evaluate(
      `(() => { const id = document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') || ''; return id && id !== ${JSON.stringify(refusedVersionId)} ? id : '' })()`,
    ),
    'second sealed objective version',
  ).catch(() => fail('换目标后没有密封出新的版本'))
  await until(
    () => evaluate(`location.search.includes(${JSON.stringify(answeredVersionId)})`),
    'answered version id in url',
  ).catch(() => fail('新版本的 ID 没有写进 URL'))
  console.log(`PASS 换一个能力目标 → 版本 ${answeredVersionId}（可执行，等待作答）`)

  await until(
    () => evaluate('!document.body.innerText.includes("正在读取证据…")'),
    'evidence read settled again',
  )
  await waitUntilStable(
    evaluate,
    `document.querySelector('[data-objective-instrument-status]')?.getAttribute('data-objective-instrument-status') ?? ''`,
    'instrument panel stable again',
  )
  assert.equal(
    await evaluate(clickTestId('objective-instrument-generate')),
    true,
    '找不到「生成仪器」按钮',
  )
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="objective-answer-input"]\'))'),
    'instrument answer input',
  ).catch(async () => {
    const state = await evaluate(
      `document.querySelector('[data-objective-instrument-status]')?.getAttribute('data-objective-instrument-status') ?? 'MISSING'`,
    )
    throw new Error(`生成仪器后没有出现作答输入（instrument=${state}）\n--- body ---\n${await bodyText()}`)
  })

  async function answer(text) {
    // 上一题提交期间按钮是 disabled、输入框会被清空；等界面回到「可再提交」
    // 状态再动手，否则点击落在 disabled 按钮上什么也不会发生。
    await until(
      () => evaluate(`(() => {
        const submit = document.querySelector('[data-testid="objective-answer-submit"]')
        const input = document.querySelector('[data-testid="objective-answer-input"]')
        return Boolean(submit) && Boolean(input) && !submit.disabled && input.value === ''
      })()`),
      'answer form ready',
    )
    const beforeCount = (await objectiveApi(`/api/objectives/${answeredVersionId}/evidence`)).records.length
    await evaluate(setValue('[data-testid="objective-answer-input"]', text))
    await evaluate(clickTestId('objective-answer-submit'))
    let lastSeen = 'still zero records'
    await until(async () => {
      try {
        const current = (await objectiveApi(`/api/objectives/${answeredVersionId}/evidence`)).records.length
        lastSeen = `records=${current} (before=${beforeCount})`
        return current > beforeCount
      } catch (error) {
        lastSeen = `read failed: ${error.message ?? error}`
        return false
      }
    }, `attempt recorded for ${JSON.stringify(text)}`).catch(async () => {
      throw new Error(`提交作答后证据账本没有新增 Attempt（${lastSeen}）\n--- body ---\n${await bodyText()}`)
    })
  }

  await answer(FROZEN_TEXT)
  await answer(WRONG_TEXT)

  const ledger = await objectiveApi(`/api/objectives/${answeredVersionId}/evidence`)
  assert.deepEqual(
    ledger.records.map((record) => record.contribution),
    ['supporting', 'counter'],
    '同一仪器的一次满足与一次不满足应各留一条贡献',
  )
  const claim = await objectiveApi(`/api/objectives/${answeredVersionId}/claim-profile`)
  assert.equal(claim.supported, true, 'claim profile 应为支持')
  assert.equal(claim.contested, true, 'claim profile 应为反对')
  assert.deepEqual(claim.coverageReasonCodes, [], '可执行仪器不应带覆盖理由')
  assert.equal(claim.coverageStatus, 'observed', '有可判定贡献即已观测')
  console.log('PASS 仪器作答：一次正确一次错误 → 账本 supporting + counter，profile 支持且反对')

  // --- 界面呈现的是后端结论 -----------------------------------------------
  await until(
    () => evaluate('document.querySelectorAll(\'[data-testid="objective-evidence-record"]\').length === 2'),
    'two ledger rows',
  ).catch(() => fail('证据账本界面没有列出两条记录'))
  const contributions = await evaluate(
    `Array.from(document.querySelectorAll('[data-testid="objective-evidence-record"]')).map(r => r.getAttribute('data-contribution'))`,
  )
  assert.deepEqual(contributions, ['supporting', 'counter'], '界面记录的顺序与贡献应来自后端账本')
  assert.equal(
    await evaluate(hasText('支持')),
    true,
    '界面应显示支持',
  )
  assert.equal(
    await evaluate(hasText('反对')),
    true,
    '界面应显示反对',
  )
  assert.equal(
    await evaluate(
      `document.querySelector('[data-testid="objective-claim-conclusion"]')?.getAttribute('data-objective-claim-conclusion')`,
    ),
    'both',
    '界面结论应是与后端一致的「支持与反对并存」',
  )
  console.log('PASS 界面只呈现后端结论：两条记录 支持 / 反对，结论 both')

  // --- 显式旧版本深链接仍然可读 --------------------------------------------
  await navigate(`${web}${threadPath}?tab=challenge&objective=${answeredVersionId}`)
  await until(
    () => evaluate(
      `document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') || ''`,
    ),
    'objective restored from url',
  ).catch(async () => {
    throw new Error(
      `刷新后没有回读到同一个目标版本（search=${await evaluate('location.search')}）\n--- body ---\n${await bodyText()}`,
    )
  })
  await until(
    () => evaluate('document.querySelectorAll(\'[data-testid="objective-evidence-record"]\').length === 2'),
    'ledger restored after reload',
  ).catch(() => fail('刷新后证据账本没有读回两条记录'))
  const afterReload = await objectiveApi(`/api/objectives/${answeredVersionId}/evidence`)
  assert.equal(afterReload.records.length, 2, '刷新只读，不产生新 Attempt')
  console.log('PASS 显式链接回读：同一版本、两条记录，Attempt 没有新增')

  // --- 增量：没有资料、没有单元、没有模型调用 ------------------------------
  const after = await readCounts()
  assert.equal(after.documents - before.documents, 0, 'documents 增量为 0')
  assert.equal(after.learningUnits - before.learningUnits, 0, 'learning_units 增量为 0')
  assert.equal(after.providerCalls - before.providerCalls, 0, 'provider_calls 增量为 0')
  assert.equal(after.threads - before.threads, 1, '整条旅程只创建一个学习线程')
  console.log(
    `PASS 增量：documents +${after.documents - before.documents} / learning_units +${after.learningUnits - before.learningUnits} / provider_calls +${after.providerCalls - before.providerCalls} / study_threads +${after.threads - before.threads}`,
  )

  // --- 后端进程重启：同一数据根、新后端进程、新浏览器会话 ------------------
  // 这一段的边界：只证明进程重启后的恢复。数据根没换，也没有真实跨日。
  const restartBefore = {
    threadId,
    threadPath,
    threadTitle: bundle.thread.title,
    // 线程记住的是它最后密封的版本：这里就是唯一有作答的那个。
    objectiveVersionId: answeredVersionId,
    refusedObjectiveVersionId: refusedVersionId,
    attemptIds: ledger.records.map((record) => record.attemptId),
    contributions: ledger.records.map((record) => record.contribution),
    claim: {
      supported: claim.supported,
      contested: claim.contested,
      coverageStatus: claim.coverageStatus,
    },
    threads: after.threads,
  }
  await writeFile(resolve(evidence, 'restart-before.json'), `${JSON.stringify(restartBefore, null, 2)}\n`)

  await closeBrowserSession(firstBrowser)
  const previousServerPid = backend.pid
  await restartBackend()
  await writeFile(
    resolve(evidence, 'restart.json'),
    `${JSON.stringify({ previousServerPid, serverPid: backend.pid, apiPort, dataDir, homeDir, at: new Date().toISOString() }, null, 2)}\n`,
  )
  console.log(`PASS 后端进程重启：pid ${previousServerPid} → ${backend.pid}，数据根不变 ${dataDir}`)

  // 新浏览器会话（新临时 profile，没有上一个会话的 localStorage）从正常入口重开。
  await openBrowserSession('restart browser session')
  await navigate(`${web}/threads`)
  const threadLink = `a[href="${threadPath}"]`
  await until(
    () => evaluate(`Boolean(document.querySelector(${JSON.stringify(threadLink)}))`),
    'thread listed after restart',
  ).catch(() => fail('线程列表里没有重启前的那个线程'))
  assert.equal(
    await evaluate(`(() => { document.querySelector(${JSON.stringify(threadLink)}).click(); return true })()`),
    true,
    '点不到线程列表里的原线程',
  )
  await until(
    () => evaluate(`location.pathname === ${JSON.stringify(threadPath)}`),
    'thread route after list click',
  ).catch(() => fail('从线程列表重开没有回到原线程路由'))
  await until(
    () => evaluate(hasText(restartBefore.threadTitle)),
    'thread title after restart',
  ).catch(() => fail('重启后线程页没有渲染原线程标题'))
  // 正常入口不带版本参数：只有线程列表点进来这一条动作。
  assert.equal(
    await evaluate('location.search.includes("objective=")'),
    false,
    `从线程列表进来的 URL 不应带 objective 参数（实际 ${await evaluate('location.search')}）`,
  )
  console.log(`PASS 新会话从线程列表重开同一线程 ${threadId}（标题仍是「${restartBefore.threadTitle}」，URL 没有版本参数）`)

  const afterRestart = await readCounts()
  assert.equal(afterRestart.threads, restartBefore.threads, '重启后线程数必须与重启前一致')
  assert.equal(afterRestart.documents - before.documents, 0, '重启后 documents 增量为 0')
  assert.equal(afterRestart.learningUnits - before.learningUnits, 0, '重启后 learning_units 增量为 0')
  assert.equal(afterRestart.providerCalls - before.providerCalls, 0, '重启后 provider_calls 增量为 0')

  const ledgerAfterRestart = await objectiveApi(`/api/objectives/${answeredVersionId}/evidence`)
  assert.deepEqual(
    ledgerAfterRestart.records.map((record) => record.attemptId),
    restartBefore.attemptIds,
    '重启后证据账本必须是重启前那批 Attempt，不能新增或重建',
  )
  assert.deepEqual(
    ledgerAfterRestart.records.map((record) => record.contribution),
    restartBefore.contributions,
    '重启后每条记录的贡献与重启前一致',
  )
  const claimAfterRestart = await objectiveApi(`/api/objectives/${answeredVersionId}/claim-profile`)
  assert.deepEqual(
    {
      supported: claimAfterRestart.supported,
      contested: claimAfterRestart.contested,
      coverageStatus: claimAfterRestart.coverageStatus,
    },
    restartBefore.claim,
    '重启后 claim profile 与重启前一致',
  )
  console.log(
    `PASS 重启后没有新增线程或重复记录：study_threads ${afterRestart.threads}，证据账本仍是 ${restartBefore.attemptIds.length} 条同一批 Attempt`,
  )

  // --- 正常入口续学：只是点了线程列表和「2. 巩固测验」，没有拼 objective 参数 ---
  const bundleAfterRestart = await objectiveApi(`/api/study-threads/${threadId}`)
  assert.equal(
    bundleAfterRestart.thread.objectiveVersionId,
    restartBefore.objectiveVersionId,
    '重启后线程在服务端仍指向同一个目标版本',
  )
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="workbench-view-quiz"]\'))'),
    'workbench view bar after restart',
  ).catch(() => fail('重启后线程页没有渲染工作台视图切换'))
  assert.equal(await evaluate(clickTestId('workbench-view-quiz')), true, '重启后找不到「2. 巩固测验」视图标签')
  await until(
    () => evaluate('Boolean(document.querySelector(\'[data-testid="thread-objective-section"]\'))'),
    'objective section after restart',
  ).catch(() => fail('重启后无来源线程没有渲染能力目标区'))
  await until(
    () => evaluate(
      `document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') || ''`,
    ),
    'objective restored from thread binding',
  ).catch(() => fail('正常入口没有回到线程保存的目标版本'))
  const versionFromList = await evaluate(
    `document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') || ''`,
  )
  assert.equal(
    versionFromList,
    restartBefore.objectiveVersionId,
    `正常入口应回到线程上次密封且有作答的版本（实际 ${versionFromList}）`,
  )
  // 版本身份来自线程的绑定，不是 URL 里预先拼进去的参数，也不是 localStorage。
  const searchAtResume = await evaluate('location.search')
  assert.equal(
    searchAtResume.includes('objective='),
    false,
    `续学入口不应依赖 URL 的 objective 参数（实际 ${searchAtResume}）`,
  )
  await until(
    () => evaluate(`document.querySelectorAll('[data-testid="objective-evidence-record"]').length === ${restartBefore.attemptIds.length}`),
    'ledger rows after restart',
  ).catch(() => fail('重启后正常入口没有读回重启前的证据账本'))
  const resumedAttemptIds = await evaluate(
    `Array.from(document.querySelectorAll('[data-testid="objective-evidence-record"]')).map(r => r.getAttribute('data-attempt-id'))`,
  )
  assert.deepEqual(
    resumedAttemptIds,
    restartBefore.attemptIds,
    '正常入口读回的必须是重启前那批 Attempt',
  )
  assert.deepEqual(
    await evaluate(
      `Array.from(document.querySelectorAll('[data-testid="objective-evidence-record"]')).map(r => r.getAttribute('data-contribution'))`,
    ),
    restartBefore.contributions,
    '重启后界面上的记录与重启前同一批贡献',
  )
  assert.equal(
    await evaluate(
      `document.querySelector('[data-testid="objective-claim-conclusion"]')?.getAttribute('data-objective-claim-conclusion')`,
    ),
    'both',
    '重启后结论仍来自同一份 claim profile',
  )
  console.log(
    `PASS 正常入口续学：从线程列表点回、切到「2. 巩固测验」即回到版本 ${versionFromList}，两条同一批 Attempt 与结论 both，URL 无 objective 参数`,
  )

  // --- 显式旧版本深链接在新会话里仍然可读 ----------------------------------
  await navigate(`${web}${threadPath}?tab=challenge&objective=${refusedVersionId}`)
  await until(
    () => evaluate(
      `document.querySelector('[data-testid="thread-objective-section"]')?.getAttribute('data-objective-version-id') === ${JSON.stringify(refusedVersionId)}`,
    ),
    'explicit older version readback',
  ).catch(() => fail('显式旧版本深链接没有读回那个版本'))
  await until(
    () => evaluate('!document.body.innerText.includes("正在读取证据…")'),
    'older version evidence settled',
  )
  const refusedLedgerAfterRestart = await objectiveApi(`/api/objectives/${refusedVersionId}/evidence`)
  assert.equal(
    refusedLedgerAfterRestart.records.length,
    0,
    '那个被拒的旧版本仍然没有 Attempt',
  )
  await until(
    () => evaluate(
      `document.querySelector('[data-testid="objective-claim-conclusion"]')?.getAttribute('data-objective-claim-conclusion') === 'no_instrument'`,
    ),
    'older version conclusion',
  ).catch(() => fail('旧版本的覆盖结论没有按后端显示'))
  console.log(`PASS 显式旧版本 ${refusedVersionId} 仍可按 URL 打开，结论仍是 no_instrument 且没有伪造 Attempt`)

  await writeFile(
    resolve(evidence, 'result.json'),
    `${JSON.stringify({
      result: 'PASS',
      scope: 'backend process restart on the same isolated data root',
      ...candidateIdentity(),
      threadId,
      // 线程最后密封、也是唯一有作答的版本：正常入口回到的就是它。
      objectiveVersionId: answeredVersionId,
      // 同一线程里更早密封、被覆盖、只剩显式链接可读的版本。
      supersededObjectiveVersionId: refusedVersionId,
      attemptIds: restartBefore.attemptIds,
      contributions: restartBefore.contributions,
      threadsBeforeRestart: restartBefore.threads,
      threadsAfterRestart: afterRestart.threads,
      objectiveVersionFromThreadList: versionFromList || null,
      resumedWithoutObjectiveParam: !searchAtResume.includes('objective='),
      resumedAttemptIds,
      resumeSearch: searchAtResume,
      supersededVersionRecordsAfterRestart: refusedLedgerAfterRestart.records.length,
      counts: {
        documents: afterRestart.documents - before.documents,
        learningUnits: afterRestart.learningUnits - before.learningUnits,
        providerCalls: afterRestart.providerCalls - before.providerCalls,
        studyThreads: afterRestart.threads - before.threads,
      },
    }, null, 2)}\n`,
  )
  console.log(`evidence=${evidence}`)
} catch (error) {
  failed = true
  console.error(error.message ?? error)
  console.error(`scratch=${scratch}`)
  for (const child of children) {
    const tail = child.output.trim().split('\n').slice(-15).join('\n')
    if (tail) console.error(`--- ${child.spawnfile} output ---\n${tail}`)
  }
  process.exitCode = 1
} finally {
  try { socket?.close() } catch { /* ignore */ }
  for (const child of children) {
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGTERM')
  }
  await new Promise((done) => setTimeout(done, 300))
  for (const profileDir of chromiumProfiles) {
    await rm(profileDir, { recursive: true, force: true })
  }
  // 成功即清理临时数据目录；失败保留下来供取证。重启恢复的证据在 .logs/free-journey/ 下，
  // 与 scratch 分开，两种结果都保留。
  if (!failed) {
    await rm(scratch, { recursive: true, force: true })
    console.log(`free-journey browser check finished; evidence=${evidence}`)
  } else {
    console.error(`scratch=${scratch}`)
    console.error(`evidence=${evidence}`)
    console.error('保留本次临时数据目录用于取证；取证后可自行删除')
  }
}
