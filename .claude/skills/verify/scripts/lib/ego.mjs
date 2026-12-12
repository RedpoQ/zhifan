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
 *
 * profile（`config.profile`，`clean` | `real`）：
 *   - `real` 是本机真实 profile（用户登录态 + 已装扩展），建 space 时显式传它的
 *     `profileId`，与不传 `profileId` 的默认行为同一个 profile。
 *   - `clean` 是**本次、本阶段专用**的 profile：每次都用 `ego.createProfile(name)`
 *     现建一个，名字带阶段与启动时间戳，跑完用 `ego.deleteProfile(id)` 删掉本次建的那个。
 *     两个阶段因此永远是两个不同 profile，重启阶段不可能从浏览器的 localStorage
 *     或 cookie 里继承上一阶段的草稿（#529：两阶段共用 `zhifan-verify-clean` 时，
 *     「重启恢复」证明不了服务端持久化）。
 *   - 两档都不使用「不传 profileId」这种隐式默认，否则一旦专用 profile 建不出来就会
 *     静默跑在真实 profile 上。`deleteProfile` 只接受 `createProfile` 建出来的 id，
 *     所以本驱动结构上删不掉用户自己建的 profile。
 *   - `profileId` 只是建 space 的参数（实测：`help("profiles")` 指向 `profiles()`，
 *     `help("taskSpace")` 写明 `profileId` 仅建新 space 时生效），所以每个 space
 *     都要重新传；同一个名字的 space 会被复用，名字因此带时间戳。
 *   - 专用 profile 仍不是 hermetic 环境：它是真实 Chromium profile，机器级外部扩展
 *     （例如迅雷的支持扩展）会被动装进来。
 */

const ACTION_TIMEOUT = 30_000
const ASSERT_TIMEOUT = 5_000
/** 候选选择器的探测预算：只在已经等过页面状态的步骤上使用，不替代动作超时。 */
const SELECTOR_PROBE_TIMEOUT = 2_000

/**
 * 专用 profile 的名字前缀。完整名字是 `<前缀>-<阶段>-<启动时间戳>`：每个阶段各建一个，
 * 跑完删掉。`drive-browser.mjs` 只转发档位，不重复这个名字。
 */
export const CLEAN_PROFILE_PREFIX = 'zhifan-verify-clean'

/** 属性选择器里的转义：反斜杠与双引号在选择器字符串里必须加倍。 */
export function escapeAttr(value) {
  return String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"')
}

/**
 * 一个 `role` 目标的选择器候选，按优先级排列（`egoSelectors` 的 role 分支就是它）。
 *
 * ego 的 `loc=role` 只接受 name / name*，没有 level，所以带 level 的标题退回标签等价物。
 * `loc=role:<角色>[name*="…"]` 对 `<button role="option">` 这类非交互元素角色是否成立
 * 没有实测（0.6.4.28 上没跑过），所以包含匹配时再给一条同名 CSS 文本候选：`:has-text`
 * 与 `>> nth=0` 都是本驱动已在用的写法（见 `linkContaining`）。它只是 role 候选之后的
 * 一条退路，不取代 role 定位。
 *
 * 抽成导出的纯函数，是因为这个回退在整条旅程里只会命中一次、失败一次也很难归因，
 * 所以由 `ego-locator.test.mjs` 用 `node --test` 直接把候选顺序钉住。
 */
export function egoRoleSelectors({ role, name, match, level } = {}) {
  if (role === 'heading' && level) {
    return [`css=h${level}:text-is("${escapeAttr(name)}")`]
  }
  const namePart =
    match === 'substring'
      ? `name*="${escapeAttr(name)}"`
      : `name="${escapeAttr(name)}"`
  const candidates = [`loc=role:${role}[${namePart}]`]
  if (match === 'substring') {
    candidates.push(
      `css=[role="${escapeAttr(role)}"]:has-text("${escapeAttr(name)}") >> nth=0`,
    )
  }
  return candidates
}

/** 本机 ego lite 的用户数据根。每个 profile 是它下面的一个目录：`<root>/<profileId>`。 */
function egoUserDataDir(nodePath) {
  const localAppData =
    process.env.LOCALAPPDATA ?? (process.env.USERPROFILE ? nodePath.join(process.env.USERPROFILE, 'AppData', 'Local') : null)
  if (!localAppData) return null
  return nodePath.join(localAppData, 'Citro Labs', 'ego lite', 'User Data')
}

/** 把 `__MSG_extName__` 这类本地化名字换成可读文本；换不出来就原样返回。 */
async function localizedName(fs, nodePath, packageDir, rawName) {
  if (typeof rawName !== 'string' || !rawName.startsWith('__MSG_')) return rawName ?? null
  const key = rawName.slice('__MSG_'.length, -'__'.length)
  for (const locale of ['en', 'en_US', 'zh_CN']) {
    try {
      const file = nodePath.join(packageDir, '_locales', locale, 'messages.json')
      const messages = JSON.parse(await fs.readFile(file, 'utf8'))
      for (const [name, value] of Object.entries(messages)) {
        if (name.toLowerCase() === key.toLowerCase() && value?.message) return value.message
      }
    } catch (error) {
      // 这个语言没有就换下一个；全都没有就返回原始 token。
    }
  }
  return rawName
}

/**
 * profile 目录里的扩展清单，直接读磁盘而不是读页面：注入节点只是一部分扩展的表现。
 * `Extensions/Temp` 是 Chromium 的临时目录，不算扩展。
 */
async function listExtensions(fs, nodePath, userDataDir, profileId) {
  if (!userDataDir || !profileId) {
    return { dir: null, extensions: [], error: '读不到 profile 目录：缺 LOCALAPPDATA/USERPROFILE 或 profileId' }
  }
  const dir = nodePath.join(userDataDir, profileId, 'Extensions')
  let entries
  try {
    entries = await fs.readdir(dir)
  } catch (error) {
    if (error.code === 'ENOENT') return { dir, extensions: [], error: null }
    return { dir, extensions: [], error: `读取 ${dir} 失败：${error.code ?? error.message}` }
  }
  const extensions = []
  for (const id of entries.filter((entry) => entry !== 'Temp').sort()) {
    const packageDir = nodePath.join(dir, id)
    let manifest = null
    let manifestDir = null
    let version = null
    let versions = []
    try {
      versions = (await fs.readdir(packageDir)).sort()
    } catch (error) {
      versions = []
    }
    for (const candidate of versions) {
      try {
        const candidateDir = nodePath.join(packageDir, candidate)
        manifest = JSON.parse(await fs.readFile(nodePath.join(candidateDir, 'manifest.json'), 'utf8'))
        manifestDir = candidateDir
        version = manifest.version ?? candidate
        break
      } catch (error) {
        // 版本目录里没有 manifest.json 就继续找；都没有就只报 id。
      }
    }
    extensions.push({
      id,
      name: await localizedName(fs, nodePath, manifestDir ?? nodePath.join(packageDir, versions[0] ?? ''), manifest?.name),
      version,
    })
  }
  return { dir, extensions, error: null }
}

/**
 * 按档决定这次用哪个 profile。
 *
 * `profiles()` 是 `help("profiles")` 给出的入口；`ego.createProfile(name)` 与
 * `ego.deleteProfile(id)` 是同一次运行里的底层入口（`help()` 没有列它们）。缺
 * `createProfile` 就直接报错，不退回默认 profile，也不复用人工建的 profile：
 * 复用无法证明两个阶段用的不是同一个 profile。
 */
async function resolveProfile(mode, phase) {
  const listed = await profiles()
  const defaultId = listed.find((entry) => entry.isDefault)?.id ?? null
  if (mode === 'real') {
    return {
      mode,
      id: defaultId,
      name: listed.find((entry) => entry.id === defaultId)?.name ?? '<ego 默认 profile>',
      created: false,
      source: defaultId ? 'profiles() 报告的默认 profile' : 'profiles() 没有报告默认 profile，退回 ego 隐式默认',
    }
  }
  const name = `${CLEAN_PROFILE_PREFIX}-${phase}-${Date.now()}`
  const resolved = await createCleanProfile(name)
  if (resolved.id === defaultId) {
    throw new Error(`BLOCKED: clean 档拿到的 profileId ${resolved.id} 就是默认（真实）profile，拒绝在真实 profile 上跑 clean 档`)
  }
  return { mode, ...resolved }
}

async function createCleanProfile(name) {
  // 必须当方法调：拆出来单调会抛 `Illegal invocation`。
  const egoApi = globalThis.ego
  if (typeof egoApi?.createProfile !== 'function') {
    throw new Error(
      `BLOCKED: 这个 ego lite 没有 createProfile，无法程序化创建本次专用的 profile「${name}」。` +
        '每个阶段必须有自己的 profile，复用人工建的 profile 证明不了阶段隔离。升级 ego lite 后重跑同一命令。',
    )
  }
  const created = await egoApi.createProfile(name)
  const hit = (await profiles()).find((entry) => entry.id === created?.id)
  if (!hit) {
    throw new Error(`BLOCKED: ego 报告创建了 profile ${JSON.stringify(created)}，但 profiles() 没有列出它，无法确认专用 profile 生效`)
  }
  return { id: hit.id, name: hit.name, created: true, source: '本次运行创建了本阶段专用的 profile' }
}

/**
 * 删掉本次建的那个专用 profile；`real` 档与「不是本次建的」一律不动。
 * 只删 `ego.createProfile` 建出来的 id，所以用户自己建的 profile 不会被误删。
 */
async function releaseOwnProfile(profile) {
  if (profile.mode !== 'clean' || !profile.created) return null
  const egoApi = globalThis.ego
  if (typeof egoApi?.deleteProfile !== 'function') return { deleted: false, error: 'ego 没有 deleteProfile，无法删除本次建的专用 profile' }
  try {
    await egoApi.deleteProfile(profile.id)
  } catch (error) {
    return { deleted: false, error: String(error?.message ?? error).split('\n')[0] }
  }
  let stillListed = null
  try {
    stillListed = (await profiles()).some((entry) => entry.id === profile.id)
  } catch (error) {
    stillListed = null
  }
  if (stillListed === false) return { deleted: true, stillListed }
  return {
    deleted: false,
    stillListed,
    error: stillListed === null ? '删除后 profiles() 读不到，无法确认结果' : `deleteProfile(${profile.id}) 已返回，但 profiles() 还列着它`,
  }
}

export async function createEgoDriver(config) {
  const fs = await import('node:fs/promises')
  const nodePath = await import('node:path')

  const phase = config.phase
  const stats = { passed: 0, failed: 0, skipped: 0 }
  const pageErrors = []
  const consoleErrors = []
  const apiFailures = []
  // 「产品按契约拒绝」单独记：它不是故障，但也不能静默丢掉（#684）。
  const contractRefusals = []
  // 响应事件里没有请求方法，只能从 `Network.requestWillBeSent` 记住 requestId -> method。
  const requestMethods = new Map()
  // 分类要读响应体，所以是异步的；`drainEvents` 会等完它们，汇总时不会「先记失败再改判」。
  const pendingApiFacts = []
  // `isRecordedApiStatus` / `classifyApiResponse` 来自 `lib/journey.mjs`：`drive-browser.mjs`
  // 把两个文件内联成同一个脚本、同一个作用域，所以这里能直接用，不需要 import
  //（本文件从不被单独 import）。判据本身只写在 journey.mjs 一处。
  const appOrigin = new URL(config.uiUrl).origin
  const actionLog = nodePath.join(config.evidence, phase === 'primary' ? 'browser-actions.jsonl' : 'browser-actions-restart.jsonl')

  await fs.mkdir(config.evidence, { recursive: true })
  await fs.writeFile(actionLog, '')

  const profile = await resolveProfile(config.profile === 'real' ? 'real' : 'clean', phase)
  console.log(`[ego] profile 档=${profile.mode} id=${profile.id ?? '<隐式默认>'} name=${profile.name} created=${profile.created} 来源=${profile.source}`)

  const task = await taskSpace(config.spaceName, profile.id ? { profileId: profile.id } : {})
  const existing = await task.pages()
  const page = existing[0] ?? (await task.newPage())
  const evidenceGaps = []
  let screenshotTimeoutAt
  /** 本次阶段的 profile 证据；由 `beginSession` 写，`close` 末尾补上清理结果。 */
  let profileRecord = null
  const profileEvidenceName = `ego-profile-${phase}.json`

  await page.cdp('egoAutomated.disable')
  await page.cdp('Runtime.enable')
  await page.cdp('Network.enable')
  const contexts = new Map()

  const firstLine = (error) => String(error?.message ?? error).split('\n')[0]

  /**
   * 把这次实际生效的 profile 写成本阶段自己的证据（`ego-profile-<phase>.json`），
   * 并打印：档位、id、名字、目录、扩展清单、落地页节点数。节点数在 `beginSession`
   * 的同一个页面状态上取，两阶段可比。文件名带阶段，两个阶段各自留一份。
   */
  async function recordProfile() {
    const userDataDir = egoUserDataDir(nodePath)
    const inventory = await listExtensions(fs, nodePath, userDataDir, profile.id)
    let nodeCount = null
    try {
      nodeCount = await page.evaluate(() => document.querySelectorAll('*').length)
    } catch (error) {
      nodeCount = null
    }
    profileRecord = {
      phase,
      mode: profile.mode,
      id: profile.id,
      name: profile.name,
      created: profile.created,
      source: profile.source,
      dir: inventory.dir ? nodePath.dirname(inventory.dir) : null,
      extensionsDir: inventory.dir,
      extensionCount: inventory.extensions.length,
      extensions: inventory.extensions,
      extensionError: inventory.error,
      nodeCount,
      uiUrl: config.uiUrl,
      measuredAt: new Date().toISOString(),
      cleanup: null,
    }
    await writeProfileRecord()
    console.log(`[ego] profile ${profileEvidenceName} 目录=${profileRecord.dir ?? '<未解析>'} 扩展=${profileRecord.extensionCount} 节点=${nodeCount ?? '<未取到>'}`)
    console.log(`[ego] profile 扩展清单=${JSON.stringify(inventory.extensions.map((item) => `${item.name ?? item.id}@${item.version ?? '?'}`))}`)
    if (inventory.error) console.log(`[ego] profile 扩展清单不完整：${inventory.error}`)
  }

  async function writeProfileRecord() {
    await fs.writeFile(nodePath.join(config.evidence, profileEvidenceName), `${JSON.stringify(profileRecord, null, 2)}\n`)
  }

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
   * 两档都是真实浏览器 profile，浏览器扩展的报错不属于被测应用。
   */
  async function drainEvents() {
    let events
    try {
      events = await page.events()
    } catch (error) {
      // 读不到事件也要把已登记的响应体分类等完（#684），不能在这里丢掉它们。
      events = []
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
      if (event.method === 'Network.requestWillBeSent') {
        const method = params.request?.method
        if (method) requestMethods.set(params.requestId, method)
        continue
      }
      if (event.method === 'Network.responseReceived') {
        const response = params.response ?? {}
        if (!String(response.url ?? '').startsWith(config.apiUrl)) continue
        // 2xx/3xx 不记，也不去读它们的体；其余都要分类（#684）。
        if (!isRecordedApiStatus(response.status)) continue
        pendingApiFacts.push(recordApiFact({ requestId: params.requestId, url: response.url, status: Number(response.status) }))
      }
    }
    // 读完本批次的响应体再返回：判据在体里（`detail.code`），不能只看状态码。
    if (pendingApiFacts.length) await Promise.allSettled(pendingApiFacts.splice(0))
  }

  /** 读一条响应的体并分类；读不到体就只剩状态码，按失败记（不放行）。 */
  async function recordApiFact({ requestId, url, status }) {
    let bodyText = null
    try {
      const read = await page.cdp('Network.getResponseBody', { requestId })
      bodyText = read?.body ?? null
      if (bodyText && read?.base64Encoded) {
        bodyText = typeof Buffer === 'function' ? Buffer.from(bodyText, 'base64').toString('utf8') : null
      }
    } catch (error) {
      bodyText = null
    }
    const verdict = classifyApiResponse({
      apiUrl: config.apiUrl,
      llmEnabled: config.llmEnabled,
      method: requestMethods.get(requestId) ?? null,
      url,
      status,
      bodyText,
    })
    if (!verdict) return
    if (verdict.kind === 'refusal') contractRefusals.push(verdict.fact)
    else apiFailures.push(verdict.fact)
  }

  function roleTag(role) {
    if (role === 'button') return 'button'
    if (role === 'link') return 'a'
    if (role === 'tab') return '[role="tab"]'
    throw new Error(`ego 驱动不支持在容器内按角色 ${role} 定位；请用 button/link/tab 或 css 目标`)
  }

  /**
   * 一个目标的选择器候选，按优先级排列。
   *
   * 旅程描述的是「名字」，也就是可访问名；ego 的 `:text-is` 匹配的却是元素文本。
   * 像大纲按钮那样 `aria-label="Active recall"`、正文里还挂着「12 字 · 1 段」计数
   * 的控件，文本匹配一个都命中不了（#410 实测：11 条断言通过后卡在这里）。
   * ego 又不接受选择器列表（逗号会被判成非法 locator），所以按顺序试：先按可访问名，
   * 再退回文本。document 作用域的 `loc=role:...[name=]` 本来就是可访问名，保持原样。
   */
  function egoSelectors(target) {
    switch (target.kind) {
      case 'css':
        return [target.selector]
      case 'testId':
        return [`loc=css:[data-testid="${escapeAttr(target.id)}"]`]
      case 'label':
        return [`loc=css:[aria-label="${escapeAttr(target.name)}"]`]
      case 'role':
        // 候选顺序与理由见 `egoRoleSelectors`。
        return egoRoleSelectors(target)
      case 'inside': {
        const tag = roleTag(target.role)
        const name = escapeAttr(target.name)
        return [`css=${target.scope} ${tag}[aria-label="${name}"]`, `css=${target.scope} ${tag}:text-is("${name}")`]
      }
      case 'linkContaining':
        return [`css=a:has-text("${escapeAttr(target.text)}") >> nth=0`]
      default:
        throw new Error(`未知的定位目标：${JSON.stringify(target)}`)
    }
  }

  /**
   * 候选里第一个已经出现在页面上的选择器；都不在就返回第一个候选，让动作自己等、
   * 并在失败时报出全部候选。探测很便宜（2s 上限），命中的那个才带完整超时。
   */
  async function firstSelector(target, state) {
    const candidates = egoSelectors(target)
    for (const selector of candidates) {
      try {
        await page.waitForSelector(selector, { state, timeout: SELECTOR_PROBE_TIMEOUT })
        return selector
      } catch (error) {
        // 这个候选没命中就换下一个；全都没命中由调用方按第一个候选动作。
      }
    }
    return candidates[0]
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
    contractRefusals,
    drainEvents,

    /**
     * 本次静默使用本阶段专用的新 profile，客户端存储本来就是空的；还是清一次本源
     * 的 localStorage/sessionStorage（不动 cookie），与 Playwright 的新 context 对齐。
     * profile 证据在同一个落地页状态上取，两阶段的节点数才可比。
     */
    async beginSession() {
      await page.goto(config.uiUrl, { waitUntil: 'load', timeout: ACTION_TIMEOUT })
      await page.evaluate(() => {
        window.localStorage.clear()
        window.sessionStorage.clear()
      })
      await drainEvents()
      await recordProfile()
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
      const candidates = egoSelectors(target)
      const selector = await firstSelector(target, 'attached')
      const clickOptions = { timeout: options.timeout ?? ACTION_TIMEOUT }
      if (options.label) clickOptions.label = options.label
      try {
        await page.click(selector, clickOptions)
      } catch (error) {
        throw new Error(`期望点击 ${describeTarget(target)}（${candidates.join(' | ')}），实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async fill(target, text) {
      const candidates = egoSelectors(target)
      const selector = await firstSelector(target, 'attached')
      try {
        await page.fill(selector, text, { timeout: ACTION_TIMEOUT })
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)}（${candidates.join(' | ')}）输入 ${JSON.stringify(text)}，实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async setFiles(target, file) {
      const candidates = egoSelectors(target)
      const selector = await firstSelector(target, 'attached')
      try {
        await page.setInputFiles(selector, file)
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)}（${candidates.join(' | ')}）选择文件 ${file}，实际失败：${firstLine(error)}（URL ${await safeUrl()}）`)
      }
      await drainEvents()
    },

    async assertVisible(target, options = {}) {
      const timeout = options.timeout ?? ASSERT_TIMEOUT
      const candidates = egoSelectors(target)
      const selector = await firstSelector(target, 'visible')
      try {
        await page.waitForSelector(selector, { state: 'visible', timeout })
      } catch (error) {
        stats.failed += 1
        throw new Error(`期望可见：${describeTarget(target)}（${candidates.join(' | ')}）；实际：${firstLine(error)}（URL ${await safeUrl()}）；快照片段 ${await snapshotExcerpt()}`)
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
      const previousGapCount = evidenceGaps.length
      const recordGap = async (stage, status, message) => {
        const gap = { artifact: name, stage, status, message, url: await safeUrl() }
        evidenceGaps.push(gap)
        await driver.writeEvidence(`${name}.${stage}.capture-failure.json`, `${JSON.stringify(gap, null, 2)}\n`)
        await driver.action('proof-gap', { artifact: name, stage, status })
      }
      const capture = async (stage, act) => {
        try {
          await act()
        } catch (error) {
          const message = firstLine(error)
          if (stage === 'screenshot' && /did not answer Page\.captureScreenshot within/i.test(message)) {
            screenshotTimeoutAt = name
          }
          await recordGap(stage, 'FAIL', message)
        }
      }
      if (screenshotTimeoutAt) {
        await recordGap('screenshot', 'NOT RUN', `Page.captureScreenshot already timed out at ${screenshotTimeoutAt}`)
      } else {
        await capture('screenshot', () => page.screenshot({ path: nodePath.join(config.evidence, `${name}.png`) }))
      }
      await capture('aria-snapshot', async () => {
        await fs.writeFile(nodePath.join(config.evidence, `${name}.aria.txt`), await page.snapshot({ scope: 'full_page' }))
      })
      if (evidenceGaps.length === previousGapCount) {
        await driver.action('proof-captured', { artifact: name })
      }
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
      // 只删本次建的那个专用 profile；`real` 档与不是本次建的 profile 一律不动。
      const cleanup = await releaseOwnProfile(profile)
      if (cleanup && profileRecord) {
        profileRecord = { ...profileRecord, cleanup: { ...cleanup, at: new Date().toISOString() } }
        try {
          await writeProfileRecord()
        } catch (error) {
          console.log(`[ego] 写 profile 清理结果失败：${firstLine(error)}`)
        }
        console.log(`[ego] profile 清理=${JSON.stringify(profileRecord.cleanup)}`)
      } else if (cleanup) {
        console.log(`[ego] profile 清理=${JSON.stringify(cleanup)}（没有 profile 证据可补写）`)
      }
    },
  }

  return Object.assign(driver, { evidenceGaps: () => [...evidenceGaps] })
}
