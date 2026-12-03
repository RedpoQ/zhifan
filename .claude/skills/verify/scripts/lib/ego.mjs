/**
 * ego 驱动：让同一个资料旅程跑在 ego lite 上。
 *
 * 这个文件**在 ego 里跑**，不是在启动它的 WSL Node.js 里跑。`drive-browser.mjs`
 * 把它和 `lib/journey.mjs` 的源码内联成一个任务脚本，用 stdin 喂给
 * `ego-browser nodejs`，所以这里必须保持零 import（Node 内建模块用动态 import），
 * 并且收到的每个文件路径都已经由 WSL 侧用 `wslpath -w` 转成 Windows 路径。
 *
 * 以下事实是对 ego lite 0.6.4.28 实测得到的，报告里也记了同样的内容：
 *   - 元素操作接受 `loc=role:<角色>[name="..."]`、`loc=role:<角色>[name*="..."]`、
 *     `loc=css:<css>`、`css=<容器> <标签>:text-is("...")`、`css=<css> >> nth=N`
 *     和裸 CSS。快照里的 `ref`/`@12` 在下一次 `ego-browser nodejs` 进程里就是
 *     stale，所以这个驱动一律不用 ref。
 *   - `page.screenshot({ path })` 返回它写下的绝对路径（字符串）。UNC 路径
 *     `\\wsl.localhost\...` 可用，所以截图直接落在 WSL 的证据目录里。
 *   - `goto(..., { waitUntil: "networkidle" })` 在 Vite dev server 上不会收敛
 *     （HMR socket 一直有流量），所以这里只等 `load`，具体状态由每一步的断言等。
 *   - `page.events()` 会排空 CDP 事件缓冲；`Runtime.consoleAPICalled`、
 *     `Runtime.exceptionThrown`、`Network.responseReceived` 提供与 Playwright
 *     context 相同的控制台错误 / 页面错误 / 接口 5xx 信号。
 *   - ego 默认把页面控制台消息对 CDP 隐藏，需要先 `page.cdp("egoAutomated.disable")`
 *     再 `Runtime.enable`；这是 ego 文档里的调试开关，只影响本次这一个页面。
 */

const ACTION_TIMEOUT = 30_000
const ASSERT_TIMEOUT = 5_000

export async function createEgoDriver(config) {
  const fs = await import('node:fs/promises')
  const nodePath = await import('node:path')

  const phase = config.phase
  const stats = { passed: 0, failed: 0, skipped: 0 }
  const pageErrors = []
  const consoleErrors = []
  const apiFailures = []
  const appOrigin = new URL(config.uiUrl).origin
  const actionLog = nodePath.join(config.evidence, phase === 'primary' ? 'browser-actions.jsonl' : 'browser-actions-restart.jsonl')

  await fs.mkdir(config.evidence, { recursive: true })
  await fs.writeFile(actionLog, '')

  const task = await taskSpace(config.spaceName)
  const existing = await task.pages()
  const page = existing[0] ?? (await task.newPage())

  await page.cdp('egoAutomated.disable')
  await page.cdp('Runtime.enable')
  await page.cdp('Network.enable')
  const contexts = new Map()

  const firstLine = (error) => String(error?.message ?? error).split('\n')[0]

  async function safeUrl() {
    try {
      return await page.url()
    } catch (error) {
      return `<读不到 URL：${firstLine(error)}>`
    }
  }

  async function snapshotExcerpt() {
    try {
      const snapshot = await page.snapshot()
      return snapshot
        .split('\n')
        .map((line) => line.trim())
        .filter((line) => line.length > 0)
        .slice(1, 25)
        .join(' / ')
    } catch (error) {
      return `<快照失败：${firstLine(error)}>`
    }
  }

  async function pageTextExcerpt() {
    try {
      const text = await page.evaluate(() => (document.body?.innerText ?? '').replace(/\s+/g, ' ').trim())
      return text.slice(0, 300)
    } catch (error) {
      return `<读不到页面文本：${firstLine(error)}>`
    }
  }

  /**
   * 排空 CDP 事件缓冲。只记录应用自身来源的控制台错误与未捕获异常：
   * ego 用的是真实 profile，浏览器扩展的报错不属于被测应用。
   */
  async function drainEvents() {
    let events
    try {
      events = await page.events()
    } catch (error) {
      return
    }
    for (const event of events) {
      const params = event?.params ?? {}
      if (event.method === 'Runtime.executionContextCreated') {
        const context = params.context ?? {}
        contexts.set(context.id, context.origin ?? context.auxData?.frameId ?? '')
        continue
      }
      if (event.method === 'Runtime.consoleAPICalled' && params.type === 'error') {
        const origin = contexts.get(params.executionContextId) ?? ''
        if (!origin.startsWith(appOrigin)) continue
        const args = Array.isArray(params.args) ? params.args : []
        consoleErrors.push(args.map((arg) => arg.value ?? arg.description ?? arg.type ?? '').join(' '))
        continue
      }
      if (event.method === 'Runtime.exceptionThrown') {
        const details = params.exceptionDetails ?? {}
        const url = details.url ?? ''
        if (url && !url.startsWith(appOrigin)) continue
        const description = String(details.exception?.description ?? '').split('\n')[0]
        pageErrors.push(`${details.text ?? 'uncaught exception'}${description ? `: ${description}` : ''}`)
        continue
      }
      if (event.method === 'Network.responseReceived') {
        const response = params.response ?? {}
        if (!String(response.url ?? '').startsWith(config.apiUrl)) continue
        if (Number(response.status) >= 500) apiFailures.push({ url: response.url, status: response.status })
      }
    }
  }

  const escapeAttr = (value) => String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')

  function roleTag(role) {
    if (role === 'button') return 'button'
    if (role === 'link') return 'a'
    if (role === 'tab') return '[role="tab"]'
    throw new Error(`ego 驱动不支持在容器内按角色 ${role} 定位；请用 button/link/tab 或 css 目标`)
  }

  function egoSelector(target) {
    switch (target.kind) {
      case 'css':
        return target.selector
      case 'testId':
        return `loc=css:[data-testid="${escapeAttr(target.id)}"]`
      case 'label':
        return `loc=css:[aria-label="${escapeAttr(target.name)}"]`
      case 'role': {
        // ego 的 loc=role 只接受 name / name*，没有 level；标题层级用标签等价物。
        if (target.role === 'heading' && target.level) return `css=h${target.level}:text-is("${escapeAttr(target.name)}")`
        const name = target.match === 'substring' ? `name*="${escapeAttr(target.name)}"` : `name="${escapeAttr(target.name)}"`
        return `loc=role:${target.role}[${name}]`
      }
      case 'inside':
        return `css=${target.scope} ${roleTag(target.role)}:text-is("${escapeAttr(target.name)}")`
      case 'linkContaining':
        return `css=a:has-text("${escapeAttr(target.text)}") >> nth=0`
      default:
        throw new Error(`未知的定位目标：${JSON.stringify(target)}`)
    }
  }

  /** 需要读值（textContent / value / 计数）时用的 CSS 等价物。 */
  function cssFor(target) {
    switch (target.kind) {
      case 'css':
        return target.selector
      case 'testId':
        return `[data-testid="${escapeAttr(target.id)}"]`
      case 'label':
        return `[aria-label="${escapeAttr(target.name)}"]`
      default:
        throw new Error(`ego 驱动读取 ${target.kind} 目标需要 CSS 等价物；请用 css/testId/label 目标`)
    }
  }

  function describeTarget(target) {
    switch (target.kind) {
      case 'css':
        return `css ${target.selector}`
      case 'testId':
        return `data-testid="${target.id}"`
      case 'label':
        return `aria-label="${target.name}"`
      case 'role':
        return `${target.role} 名为「${target.name}」${target.match === 'substring' ? '（包含）' : ''}${target.level ? `（h${target.level}）` : ''}`
      case 'inside':
        return `${target.scope} 内 ${target.role} 名为「${target.name}」`
      case 'linkContaining':
        return `包含「${target.text}」的第一个链接`
      default:
        return JSON.stringify(target)
    }
  }

  async function poll(read, accept, { timeout, expected, what }) {
    const deadline = Date.now() + timeout
    let actual
    for (;;) {
      try {
        actual = await read()
      } catch (error) {
        actual = `<读取失败：${firstLine(error)}>`
      }
      if (accept(actual)) {
        stats.passed += 1
        await drainEvents()
        return actual
      }
      if (Date.now() >= deadline) {
        stats.failed += 1
        throw new Error(`${what}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}（等待 ${timeout}ms，URL ${await safeUrl()}）`)
      }
      await page.waitForTimeout(100)
    }
  }

  const driver = {
    driverName: 'ego',
    phase,
    config,
    stats,
    pageErrors,
    consoleErrors,
    apiFailures,
    drainEvents,

    /** ego 复用真实 profile，客户端存储会跨阶段保留；清掉本源的存储，与 Playwright 的新 context 对齐。 */
    async beginSession() {
      await page.goto(config.uiUrl, { waitUntil: 'load', timeout: ACTION_TIMEOUT })
      await page.evaluate(() => {
        window.localStorage.clear()
        window.sessionStorage.clear()
      })
      await drainEvents()
    },

    async goto(url) {
      try {
        await page.goto(url, { waitUntil: 'load', timeout: ACTION_TIMEOUT })
      } catch (error) {
        throw new Error(`期望打开 ${url}，实际失败：${firstLine(error)}`)
      }
      await drainEvents()
    },

    async reload() {
      try {
        await page.reload({ waitUntil: 'load', timeout: ACTION_TIMEOUT })
      } catch (error) {
        throw new Error(`期望刷新 ${await safeUrl()}，实际失败：${firstLine(error)}`)
      }
      await drainEvents()
    },

    async url() {
      return page.url()
    },

    async waitForUrl(pattern, options = {}) {
      const timeout = options.timeout ?? ACTION_TIMEOUT
      try {
        await page.waitForURL(pattern, { timeout })
      } catch (error) {
        throw new Error(`期望地址匹配 ${pattern}，实际 ${await safeUrl()}（等待 ${timeout}ms，${firstLine(error)}）`)
      }
      await drainEvents()
    },

    async click(target, options = {}) {
      const selector = egoSelector(target)
      const clickOptions = { timeout: options.timeout ?? ACTION_TIMEOUT }
      if (options.label) clickOptions.label = options.label
      try {
        await page.click(selector, clickOptions)
      } catch (error) {
        throw new Error(`期望点击 ${describeTarget(target)}（${selector}），实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async fill(target, text) {
      const selector = egoSelector(target)
      try {
        await page.fill(selector, text, { timeout: ACTION_TIMEOUT })
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)}（${selector}）输入 ${JSON.stringify(text)}，实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async setFiles(target, file) {
      const selector = egoSelector(target)
      try {
        await page.setInputFiles(selector, file)
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)}（${selector}）选择文件 ${file}，实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async assertVisible(target, options = {}) {
      const timeout = options.timeout ?? ASSERT_TIMEOUT
      const selector = egoSelector(target)
      try {
        await page.waitForSelector(selector, { state: 'visible', timeout })
      } catch (error) {
        stats.failed += 1
        throw new Error(`期望可见：${describeTarget(target)}（${selector}）；实际：${firstLine(error)}（URL ${await safeUrl()}）；快照片段 ${await snapshotExcerpt()}`)
      }
      stats.passed += 1
      await drainEvents()
    },

    async assertCount(target, expected, options = {}) {
      const selector = cssFor(target)
      return poll(
        () => page.evaluate((sel) => document.querySelectorAll(sel).length, selector),
        (actual) => actual === expected,
        { timeout: options.timeout ?? ASSERT_TIMEOUT, expected, what: `数量 ${describeTarget(target)}` },
      )
    },

    async assertText(target, expected, options = {}) {
      const selector = cssFor(target)
      return poll(
        () => page.evaluate((sel) => document.querySelector(sel)?.textContent?.trim() ?? null, selector),
        (actual) => actual === expected,
        { timeout: options.timeout ?? ASSERT_TIMEOUT, expected, what: `文本 ${describeTarget(target)}` },
      )
    },

    async assertValue(target, expected, options = {}) {
      const selector = cssFor(target)
      return poll(
        () => page.evaluate((sel) => document.querySelector(sel)?.value ?? null, selector),
        (actual) => actual === expected,
        { timeout: options.timeout ?? ASSERT_TIMEOUT, expected, what: `输入值 ${describeTarget(target)}` },
      )
    },

    async assertPageText(text, options = {}) {
      const exact = options.exact !== false
      const timeout = options.timeout ?? ASSERT_TIMEOUT
      try {
        await page.waitForFunction(
          ({ text: wanted, exact: isExact }) =>
            [...document.querySelectorAll('body *')].some((node) => {
              const value = (node.textContent ?? '').trim()
              const hit = isExact ? value === wanted : value.includes(wanted)
              return hit && node.getClientRects().length > 0
            }),
          { text, exact },
          { timeout },
        )
      } catch (error) {
        stats.failed += 1
        throw new Error(`期望页面出现文本 ${JSON.stringify(text)}（${exact ? '精确' : '包含'}）；实际：可见文本片段 ${JSON.stringify(await pageTextExcerpt())}（URL ${await safeUrl()}）`)
      }
      stats.passed += 1
      await drainEvents()
    },

    assertEqual(actual, expected, what) {
      const left = JSON.stringify(actual)
      const right = JSON.stringify(expected)
      if (left === right) {
        stats.passed += 1
        return actual
      }
      stats.failed += 1
      throw new Error(`${what}：期望 ${right}，实际 ${left}`)
    },

    assertTrue(condition, what, evidence = {}) {
      if (condition) {
        stats.passed += 1
        return true
      }
      stats.failed += 1
      throw new Error(`${what}：期望 ${JSON.stringify(evidence.expected ?? '成立')}，实际 ${JSON.stringify(evidence.actual ?? '不成立')}`)
    },

    async api(pathname) {
      const url = `${config.apiUrl}${pathname}`
      const response = await fetch(url)
      if (!response.ok) throw new Error(`期望 ${url} 返回 2xx，实际 ${response.status}`)
      return response.json()
    },

    async action(name, details = {}) {
      const row = { at: new Date().toISOString(), phase, name, url: await page.url(), ...details }
      await fs.appendFile(actionLog, `${JSON.stringify(row)}\n`)
      await drainEvents()
    },

    async proof(name) {
      await page.screenshot({ path: nodePath.join(config.evidence, `${name}.png`) })
      await fs.writeFile(nodePath.join(config.evidence, `${name}.aria.txt`), await page.snapshot({ scope: 'full_page' }))
      await driver.action('proof-captured', { artifact: name })
    },

    async writeEvidence(name, content) {
      await fs.writeFile(nodePath.join(config.evidence, name), content)
    },

    async readEvidence(name) {
      return fs.readFile(nodePath.join(config.evidence, name), 'utf8')
    },

    async close() {
      try {
        await task.finish({ keep: [] })
      } catch (error) {
        console.log(`[ego] 关闭任务空间失败：${firstLine(error)}`)
      }
    },
  }

  return driver
}
