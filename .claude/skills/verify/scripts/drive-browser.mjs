#!/usr/bin/env node
/**
 * 浏览器驱动：跑 `lib/journey.mjs` 里的资料旅程，两种驱动选一个。
 *
 *   node .claude/skills/verify/scripts/drive-browser.mjs                        # 默认 ego + clean profile
 *   node .claude/skills/verify/scripts/drive-browser.mjs --driver ego           # 强制 ego，不可用直接失败
 *   node .claude/skills/verify/scripts/drive-browser.mjs --driver playwright    # 无头 Chromium
 *   node .claude/skills/verify/scripts/drive-browser.mjs --profile real         # ego 跑在本机真实 profile 上
 *
 * `--profile` 只对 ego 有意义，两档：
 *   clean（默认）  专用 profile：每个阶段现建一个（名字带阶段与时间戳），跑完删掉本次建的那个，
 *                  无用户扩展、无登录态。两个阶段用两个不同 profile，重启恢复证的才是服务端数据。
 *   real          本机真实 profile，保留登录态与已装扩展，给需要真实登录态的 dogfood 用；
 *                  它不是隔离证据，`verify-backend-flow.sh` 的 summary 会标 `browser_profile_isolated=NO`。
 * 两档都不使用隐式默认 profile：每次建 space 都显式传 `profileId`，输出里打印
 * 本阶段的档位、id、名字、目录、扩展清单与落地页节点数（同时写 `ego-profile-<phase>.json`）。
 * clean 不是 hermetic：真实 profile 的机器级外部扩展还是会被动装进来。
 *
 * 两条路径跑的是同一份旅程代码与同一套断言，证据文件名也相同
 * （`browser-actions*.jsonl`、`browser-result*.json`、`NN-name.png`、`NN-name.aria.txt`），
 * 所以 `verify-backend-flow.sh` 的 jq 断言对两条路径都成立。
 *
 * ego 路径的实现要点（实测于 ego lite 0.6.4.28）：
 *   - `ego-browser nodejs` 在 Windows 上跑，看不到 `/tmp` 之类；证据目录与样例文件
 *     都用 `wslpath -w` 转成 `\\wsl.localhost\...` 再传进去。
 *   - 脚本从 stdin 喂进去，不从环境变量读配置（ego 不继承启动它的 shell 环境），
 *     所以配置、`lib/ego.mjs` 与 `lib/journey.mjs` 的源码都内联进同一个任务脚本；
 *     任务脚本与完整输出都带阶段名（`.logs/ego-driver-task-<phase>.mjs`、
 *     `.logs/ego-driver-<phase>.log`），两个阶段的记录不互相覆盖。
 */
import { execFile, spawn } from 'node:child_process'
import { constants as fsConstants } from 'node:fs'
import { access, appendFile, mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { resolveChromiumExecutable } from './lib/chromium.mjs'
import { allowHiddenFromEnv, egoWindowVerdict, probeEgoWindow } from './lib/ego-window.mjs'
import { classifyApiResponse, isRecordedApiStatus, llmEnabledFromEnv, runSession } from './lib/journey.mjs'

const scriptDir = path.dirname(fileURLToPath(import.meta.url))
const repoRoot = path.resolve(scriptDir, '../../../..')
const frontendPackage = path.resolve(repoRoot, 'frontend/package.json')
const EGO_APP_DIR = '/mnt/c/Program Files/Citro Labs/ego lite/Application'
const DEFAULT_EGO_BIN = path.join(EGO_APP_DIR, 'Current/ego-browser.exe')
const EGO_TIMEOUT_MS = 15 * 60 * 1000
const EGO_PROBE_TIMEOUT_MS = 45_000

const evidence = process.env.VERIFY_EVIDENCE
const uiUrl = process.env.VERIFY_UI_URL
const apiUrl = process.env.VERIFY_API_URL
const samplePath = process.env.VERIFY_SAMPLE
const expectedVersion = process.env.VERIFY_VERSION
/**
 * 这次运行是否被起成「无模型模式」。只有它为 `false` 时，`GET
 * /api/artifacts/explainers?checkModel=true` 的 503 才算产品按契约拒绝（#684）；
 * 没写或写不清都是 `null`，那样的运行里没有任何拒绝会被放行。
 */
const llmEnabled = llmEnabledFromEnv(process.env.ZHIFAN_LLM_ENABLED)
/**
 * `primary` walks the whole material journey and records what the restart has to
 * find again. `restart` runs after `scripts/verify-backend-flow.sh` stopped and
 * started the same backend on the same isolated data root, and only proves the
 * recovery in a fresh browser session.
 */
const phase = process.env.VERIFY_DRIVE_PHASE ?? 'primary'

if (phase !== 'primary' && phase !== 'restart') {
  throw new Error(`VERIFY_DRIVE_PHASE must be primary or restart, got ${phase}`)
}
const required = {
  VERIFY_EVIDENCE: evidence,
  VERIFY_UI_URL: uiUrl,
  VERIFY_API_URL: apiUrl,
  VERIFY_VERSION: expectedVersion,
  ...(phase === 'primary' ? { VERIFY_SAMPLE: samplePath } : {}),
}
for (const [name, value] of Object.entries(required)) {
  if (!value) throw new Error(`${name} is required`)
}

const config = { uiUrl, apiUrl, expectedVersion, samplePath, llmEnabled }

// --- CLI ----------------------------------------------------------------

/** `--driver` 三态：`playwright`、`ego`，或没给（null，表示默认路径）。 */
function parseDriver(argv) {
  const index = argv.indexOf('--driver')
  if (index === -1) return null
  const value = argv[index + 1]
  if (value !== 'ego' && value !== 'playwright') {
    throw new Error(`--driver 只接受 ego 或 playwright，收到 ${JSON.stringify(value)}`)
  }
  return value
}

/**
 * `VERIFY_DRIVER` 与 `--driver` 同义，供 `scripts/verify-backend-flow.sh` 这类
 * 只透传环境变量的调用方固定驱动；显式 `--driver` 优先。
 */
function resolveRequestedDriver(argv) {
  const fromArgv = parseDriver(argv)
  if (fromArgv) return fromArgv
  const fromEnv = process.env.VERIFY_DRIVER
  if (!fromEnv) return null
  if (fromEnv !== 'ego' && fromEnv !== 'playwright') {
    throw new Error(`VERIFY_DRIVER 只接受 ego 或 playwright，收到 ${JSON.stringify(fromEnv)}`)
  }
  return fromEnv
}

/** `--profile` 两档：`clean`（默认，专用 profile）与 `real`（本机真实 profile）。 */
function parseProfile(argv) {
  const index = argv.indexOf('--profile')
  if (index === -1) return null
  const value = argv[index + 1]
  if (value !== 'clean' && value !== 'real') {
    throw new Error(`--profile 只接受 clean 或 real，收到 ${JSON.stringify(value)}`)
  }
  return value
}

/** `VERIFY_PROFILE` 与 `--profile` 同义；两档都不给时是 `clean`。 */
function resolveRequestedProfile(argv) {
  const fromArgv = parseProfile(argv)
  if (fromArgv) return fromArgv
  const fromEnv = process.env.VERIFY_PROFILE
  if (!fromEnv) return 'clean'
  if (fromEnv !== 'clean' && fromEnv !== 'real') {
    throw new Error(`VERIFY_PROFILE 只接受 clean 或 real，收到 ${JSON.stringify(fromEnv)}`)
  }
  return fromEnv
}

async function resolveEgoBin() {
  const override = process.env.VERIFY_EGO_BIN
  if (override) {
    try {
      await access(override, fsConstants.X_OK)
    } catch (error) {
      return { path: null, reason: `${override} 不可执行（${error.code ?? error.message}）` }
    }
    const probe = await probeEgoBin(override)
    if (probe.ok) return { path: override, version: 'VERIFY_EGO_BIN' }
    return {
      path: null,
      reason: `${override}（VERIFY_EGO_BIN）连不上正在运行的 ego lite：${probe.detail ?? `退出码 ${probe.code}`}`,
    }
  }
  const running = await runningEgoVersions()
  if (running === null) return probeEveryEgoBin()
  if (!running.length) {
    return {
      path: null,
      reason: '没有检测到正在运行的 ego lite（不存在 mojo.CitroLabs.egolite.* 管道）。先把 ego lite 应用启动起来，再重跑同一命令。',
    }
  }
  const tried = []
  for (const version of running) {
    const bin = path.join(EGO_APP_DIR, version, 'ego-browser.exe')
    try {
      await access(bin, fsConstants.X_OK)
    } catch (error) {
      tried.push(`${version}: ${bin} 不可执行`)
      continue
    }
    const probe = await probeEgoBin(bin)
    if (probe.ok) return { path: bin, version: `${version}（与正在运行的应用一致）` }
    tried.push(`${version}: ${probe.detail ?? `退出码 ${probe.code}`}`)
  }
  return {
    path: null,
    reason:
      `正在运行的 ego lite 是 ${running.join('、')}，但没有可用的同版本 ego-browser（${tried.join('；')}）。` +
      '常见原因：ego lite 刚自动升级但应用没重启。重启 ego lite，或用 VERIFY_EGO_BIN 指到与正在运行版本匹配的 ego-browser.exe。',
  }
}

/**
 * `Application/Current` 是跟随 ego lite 自动更新的指针：CLI 升到 0.6.4.31 而应用还在
 * 0.6.4.28 时，ego-browser 只会回一句 "Failed to connect to ego_cli bootstrap"（#410 实测：
 * 那句要说 30s 才吐），把驱动环境问题说成旅程失败。ego-browser 通过
 * `mojo.CitroLabs.egolite.<版本>` 命名管道连到**正在运行**的那个应用，所以先读管道名，
 * 直接把版本对齐；读不到管道时才逐个探测。
 */
async function runningEgoVersions() {
  const pwsh = process.env.VERIFY_PWSH ?? '/mnt/c/Program Files/PowerShell/7/pwsh.exe'
  const query = "Get-ChildItem \\\\.\\pipe\\ | Where-Object Name -match 'egolite' | Select-Object -ExpandProperty Name"
  const output = await new Promise((resolve) => {
    execFile(pwsh, ['-NoProfile', '-Command', query], { timeout: 20_000 }, (error, stdout) => resolve(error ? null : stdout))
  })
  if (output === null) return null
  return output
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((name) => name.match(/egolite\.(.+)$/)?.[1] ?? null)
    .filter(Boolean)
}

/** 读不到管道时（无 pwsh）的退路：按已安装版本逐个探测。 */
async function probeEveryEgoBin() {
  const tried = []
  for (const candidate of [{ version: 'Current', bin: DEFAULT_EGO_BIN }, ...(await installedEgoBins())]) {
    try {
      await access(candidate.bin, fsConstants.X_OK)
    } catch (error) {
      tried.push(`${candidate.version}: 不可执行`)
      continue
    }
    const probe = await probeEgoBin(candidate.bin)
    if (probe.ok) return { path: candidate.bin, version: candidate.version }
    tried.push(`${candidate.version}: ${probe.detail ?? `退出码 ${probe.code}`}`)
  }
  if (!tried.length) return { path: null, reason: `${DEFAULT_EGO_BIN} 不存在` }
  return {
    path: null,
    reason:
      `没有能与正在运行的 ego lite 连上的 ego-browser（逐个探测：${tried.join('；')}）。` +
      'ego lite 应用没启动就先把应用打开；启动了但版本不同，就用 VERIFY_EGO_BIN 指到匹配的 ego-browser.exe。',
  }
}

/**
 * `Application/Current` 是跟随 ego lite 自动更新的指针：CLI 升到 0.6.4.31 而应用还在
 * 0.6.4.28 时，ego-browser 只会回一句 "Failed to connect to ego_cli bootstrap"，把驱动
 * 环境问题说成旅程失败（#410）。ego-browser 通过 `mojo.CitroLabs.egolite.<版本>` 管道
 * 连到**正在运行**的那个应用，所以按已安装版本逐个探测，选出真的能连上的那个。
 */
async function installedEgoBins() {
  const entries = await readdir(EGO_APP_DIR, { withFileTypes: true }).catch(() => [])
  return entries
    .filter((entry) => entry.isDirectory() && /^\d+(\.\d+)*$/.test(entry.name))
    .map((entry) => entry.name)
    .sort((left, right) => compareEgoVersions(right, left))
    .map((version) => ({ version, bin: path.join(EGO_APP_DIR, version, 'ego-browser.exe') }))
}

/** 版本号降序比较；`0.6.4.31` 排在 `0.6.4.28` 前。 */
function compareEgoVersions(left, right) {
  const leftParts = left.split('.').map(Number)
  const rightParts = right.split('.').map(Number)
  for (let index = 0; index < Math.max(leftParts.length, rightParts.length); index += 1) {
    const difference = (rightParts[index] ?? 0) - (leftParts[index] ?? 0)
    if (difference) return difference
  }
  return 0
}

/** 真的连一次 ego 运行时；只认退出码 0 且跑出了探测输出。
 *  连不上时 CLI 要 ~30s 才吐那句 bootstrap 错误，所以超时定得很宽（45s），
 *  超时时也把已收到的输出带出来，供诊断用。 */
function probeEgoBin(bin) {
  return new Promise((resolve) => {
    let output = ''
    let finished = false
    const tail = () => output.split('\n').map((line) => line.trim()).filter(Boolean).slice(-1)[0] ?? null
    const finish = (result) => {
      if (finished) return
      finished = true
      clearTimeout(timer)
      resolve(result)
    }
    const child = spawn(bin, ['nodejs', '-e', 'console.log("ego-probe-ok")'], { stdio: ['ignore', 'pipe', 'pipe'] })
    const timer = setTimeout(() => {
      child.kill('SIGTERM')
      finish({ ok: false, detail: `探测超时 ${EGO_PROBE_TIMEOUT_MS}ms${tail() ? `，最后输出：${tail()}` : ''}` })
    }, EGO_PROBE_TIMEOUT_MS)
    child.stdout.on('data', (chunk) => {
      output += chunk.toString('utf8')
    })
    child.stderr.on('data', (chunk) => {
      output += chunk.toString('utf8')
    })
    child.on('error', (error) => finish({ ok: false, detail: `${bin} 不可执行：${error.message}` }))
    child.on('close', (code) => {
      finish({ ok: code === 0 && output.includes('ego-probe-ok'), code, detail: tail() })
    })
  })
}

function toWindowsPath(linuxPath) {
  return new Promise((resolve, reject) => {
    execFile('wslpath', ['-w', linuxPath], (error, stdout) => {
      if (error) reject(new Error(`wslpath -w ${linuxPath} 失败：${error.message}`))
      else resolve(stdout.trim())
    })
  })
}

/** 反方向：ego 报告的 Windows profile 路径转成这个 worktree 里能看的 WSL 路径。 */
function toLinuxPath(windowsPath) {
  return new Promise((resolve) => {
    execFile('wslpath', ['-u', windowsPath], (error, stdout) => {
      resolve(error ? null : stdout.trim())
    })
  })
}

/** 内联模块时去掉顶层 `export`，其余语法保持不变。 */
function stripExports(source) {
  return source.replace(/^export\s+(?=(async\s+)?(function|const|let|class)\b)/gm, '')
}

// --- Playwright driver ---------------------------------------------------

function createPlaywrightDriver({ page, context, browser, actionLog, pageErrors, consoleErrors, apiFailures, contractRefusals, pendingApiFacts }) {
  const stats = { passed: 0, failed: 0, skipped: 0 }
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms))

  function locatorFor(target) {
    switch (target.kind) {
      case 'css':
        return page.locator(target.selector)
      case 'testId':
        return page.getByTestId(target.id)
      case 'label':
        return page.getByLabel(target.name)
      case 'role': {
        const options = { name: target.name, exact: target.match !== 'substring' }
        if (target.level) options.level = target.level
        return page.getByRole(target.role, options)
      }
      case 'inside':
        return page.locator(target.scope).getByRole(target.role, { name: target.name, exact: true })
      case 'linkContaining':
        return page.getByRole('link', { name: target.text, exact: false }).first()
      default:
        throw new Error(`未知的定位目标：${JSON.stringify(target)}`)
    }
  }

  function describeTarget(target) {
    switch (target.kind) {
      case 'css':
        return `css ${target.selector}`
      case 'testId':
        return `data-testid="${target.id}"`
      case 'label':
        return `label "${target.name}"`
      case 'role':
        return `${target.role} 名为「${target.name}」${target.match === 'substring' ? '（包含）' : ''}${target.level ? `（level ${target.level}）` : ''}`
      case 'inside':
        return `${target.scope} 内 ${target.role} 名为「${target.name}」`
      case 'linkContaining':
        return `包含「${target.text}」的第一个链接`
      default:
        return JSON.stringify(target)
    }
  }

  async function pageTextExcerpt() {
    try {
      return (await page.evaluate(() => (document.body?.innerText ?? '').replace(/\s+/g, ' ').trim())).slice(0, 300)
    } catch (error) {
      return `<读不到页面文本：${String(error?.message ?? error).split('\n')[0]}>`
    }
  }

  async function poll(read, accept, { timeout, expected, what }) {
    const deadline = Date.now() + timeout
    let actual
    for (;;) {
      try {
        actual = await read()
      } catch (error) {
        actual = `<读取失败：${String(error?.message ?? error).split('\n')[0]}>`
      }
      if (accept(actual)) {
        stats.passed += 1
        return actual
      }
      if (Date.now() >= deadline) {
        stats.failed += 1
        throw new Error(`${what}：期望 ${JSON.stringify(expected)}，实际 ${JSON.stringify(actual)}（等待 ${timeout}ms，URL ${page.url()}）`)
      }
      await sleep(100)
    }
  }

  const driver = {
    driverName: 'playwright',
    phase,
    config,
    stats,
    pageErrors,
    consoleErrors,
    apiFailures,
    contractRefusals,
    /** 等完还没结束的响应体分类（判据在体里，不能只看状态码）再返回（#684）。 */
    async drainEvents() {
      if (pendingApiFacts.length) await Promise.allSettled(pendingApiFacts.splice(0))
    },

    /** Playwright 每个驱动进程都是新 context，客户端存储本来就是空的。 */
    async beginSession() {
      await driver.action('session-start', { freshContext: true })
    },

    async goto(url) {
      await page.goto(url, { waitUntil: 'networkidle' })
      await driver.action('navigated', { to: url })
    },

    async reload() {
      await page.reload({ waitUntil: 'networkidle' })
    },

    async url() {
      return page.url()
    },

    async waitForUrl(pattern, options = {}) {
      const timeout = options.timeout ?? 30_000
      try {
        await page.waitForURL(pattern, { timeout })
      } catch (error) {
        throw new Error(`期望地址匹配 ${pattern}，实际 ${page.url()}（等待 ${timeout}ms，${String(error?.message ?? error).split('\n')[0]}）`)
      }
    },

    async click(target, options = {}) {
      try {
        await locatorFor(target).click({ timeout: options.timeout ?? 30_000 })
      } catch (error) {
        throw new Error(`期望点击 ${describeTarget(target)}，实际失败：${String(error?.message ?? error).split('\n')[0]}（URL ${page.url()}）`)
      }
    },

    async fill(target, text) {
      try {
        await locatorFor(target).fill(text, { timeout: 30_000 })
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)} 输入 ${JSON.stringify(text)}，实际失败：${String(error?.message ?? error).split('\n')[0]}（URL ${page.url()}）`)
      }
    },

    async setFiles(target, file) {
      try {
        await locatorFor(target).setInputFiles(file)
      } catch (error) {
        throw new Error(`期望向 ${describeTarget(target)} 选择文件 ${file}，实际失败：${String(error?.message ?? error).split('\n')[0]}（URL ${page.url()}）`)
      }
    },

    async assertVisible(target, options = {}) {
      const timeout = options.timeout ?? 5000
      const locator = locatorFor(target)
      try {
        await locator.waitFor({ state: 'visible', timeout })
      } catch (error) {
        let count
        try {
          count = await locator.count()
        } catch (countError) {
          count = `<计数失败：${String(countError?.message ?? countError).split('\n')[0]}>`
        }
        stats.failed += 1
        throw new Error(`期望可见：${describeTarget(target)}；实际：匹配 ${count} 个元素（${String(error?.message ?? error).split('\n')[0]}，URL ${page.url()}）`)
      }
      stats.passed += 1
    },

    async assertCount(target, expected, options = {}) {
      const locator = locatorFor(target)
      return poll(() => locator.count(), (actual) => actual === expected, {
        timeout: options.timeout ?? 5000,
        expected,
        what: `数量 ${describeTarget(target)}`,
      })
    },

    async assertText(target, expected, options = {}) {
      const locator = locatorFor(target)
      return poll(async () => ((await locator.textContent()) ?? '').trim(), (actual) => actual === expected, {
        timeout: options.timeout ?? 5000,
        expected,
        what: `文本 ${describeTarget(target)}`,
      })
    },

    async assertValue(target, expected, options = {}) {
      const locator = locatorFor(target)
      return poll(() => locator.inputValue(), (actual) => actual === expected, {
        timeout: options.timeout ?? 5000,
        expected,
        what: `输入值 ${describeTarget(target)}`,
      })
    },

    async assertPageText(text, options = {}) {
      const exact = options.exact !== false
      const timeout = options.timeout ?? 5000
      const locator = page.getByText(text, { exact }).filter({ visible: true }).first()
      try {
        await locator.waitFor({ state: 'visible', timeout })
      } catch (error) {
        stats.failed += 1
        throw new Error(`期望页面出现文本 ${JSON.stringify(text)}（${exact ? '精确' : '包含'}）；实际：可见文本片段 ${JSON.stringify(await pageTextExcerpt())}（URL ${page.url()}）`)
      }
      stats.passed += 1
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

    assertTrue(condition, what, evidenceForMessage = {}) {
      if (condition) {
        stats.passed += 1
        return true
      }
      stats.failed += 1
      throw new Error(`${what}：期望 ${JSON.stringify(evidenceForMessage.expected ?? '成立')}，实际 ${JSON.stringify(evidenceForMessage.actual ?? '不成立')}`)
    },

    async api(pathname) {
      const url = `${apiUrl}${pathname}`
      const response = await page.request.get(url)
      if (!response.ok()) throw new Error(`期望 ${url} 返回 2xx，实际 ${response.status()}`)
      return response.json()
    },

    async action(name, details = {}) {
      const row = { at: new Date().toISOString(), phase, name, url: page.url(), ...details }
      await appendFile(actionLog, `${JSON.stringify(row)}\n`)
    },

    /** 与 ego 驱动一致：截图失败打 `evidenceFailure` 标记，不冒充断言失败（#410）。 */
    async proof(name) {
      const capture = async (stage, act) => {
        try {
          await act()
        } catch (error) {
          const failure = { artifact: name, stage, message: String(error?.message ?? error).split('\n')[0], url: page.url() }
          await writeFile(path.join(evidence, `${name}.capture-failure.json`), `${JSON.stringify(failure, null, 2)}\n`).catch(() => {})
          throw Object.assign(new Error(`证据捕获失败 ${name}（${stage}）：${failure.message}（URL ${failure.url}）`), {
            evidenceFailure: failure,
          })
        }
      }
      await capture('screenshot', () => page.screenshot({ path: path.join(evidence, `${name}.png`), fullPage: true }))
      await capture('aria-snapshot', async () => writeFile(path.join(evidence, `${name}.aria.txt`), await page.locator('body').ariaSnapshot()))
      await driver.action('proof-captured', { artifact: name })
    },

    async writeEvidence(name, content) {
      await writeFile(path.join(evidence, name), content)
    },

    async readEvidence(name) {
      return readFile(path.join(evidence, name), 'utf8')
    },

    async close() {
      await context.close()
      await browser.close()
    },
  }

  return driver
}

async function runPlaywrightDriver() {
  console.log(`[drive-browser] driver=playwright phase=${phase}`)
  const require = createRequire(frontendPackage)
  const { chromium } = require('@playwright/test')
  await mkdir(evidence, { recursive: true })
  const actionLog = path.join(evidence, phase === 'primary' ? 'browser-actions.jsonl' : 'browser-actions-restart.jsonl')
  await writeFile(actionLog, '')

  const executablePath = resolveChromiumExecutable()
  if (executablePath) console.log(`[drive-browser] playwright executable=${executablePath}`)
  const browser = await chromium.launch({
    headless: true,
    ...(executablePath ? { executablePath } : {}),
  })
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } })
  const page = await context.newPage()
  const pageErrors = []
  const consoleErrors = []
  const apiFailures = []
  // 「产品按契约拒绝」单独记：它不是故障，但也不能静默丢掉（#684）。
  const contractRefusals = []
  // 分类要读响应体，所以是异步的；`drainEvents` 会等完它们，汇总时不会「先记失败再改判」。
  const pendingApiFacts = []
  /** 记一条 API 事实：契约拒绝与故障分开；读不到体就只剩状态码，按失败记。 */
  const explainerBodies = new WeakMap()
  // A navigation can discard Chromium's response body before the listener reads it.
  await page.route(url => url.href.startsWith(apiUrl) && url.pathname === '/api/artifacts/explainers' && url.searchParams.get('checkModel') === 'true', async route => {
    const request = route.request()
    if (request.method() !== 'GET') return route.continue()
    const response = await route.fetch({ maxRedirects: 0 })
    if (isRecordedApiStatus(response.status())) explainerBodies.set(request, await response.text())
    await route.fulfill({ response })
  })
  const recordApiFact = (response) => {
    const url = response.url()
    const status = response.status()
    const method = response.request().method()
    const bodyText = response.text().catch(() => explainerBodies.get(response.request()) ?? null)
    return bodyText.then((text) => {
      const verdict = classifyApiResponse({ apiUrl, llmEnabled, method, url, status, bodyText: text })
      if (!verdict) return
      if (verdict.kind === 'refusal') contractRefusals.push(verdict.fact)
      else apiFailures.push(verdict.fact)
    })
  }
  page.on('pageerror', (error) => pageErrors.push(String(error)))
  page.on('console', (message) => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  page.on('response', (response) => {
    if (!response.url().startsWith(apiUrl)) return
    // 2xx/3xx 不记，也不去读它们的体；其余都要分类（#684）。
    if (!isRecordedApiStatus(response.status())) return
    pendingApiFacts.push(recordApiFact(response))
  })

  const driver = createPlaywrightDriver({
    page,
    context,
    browser,
    actionLog,
    pageErrors,
    consoleErrors,
    apiFailures,
    contractRefusals,
    pendingApiFacts,
  })
  await driver.beginSession()
  await runSession(driver)
}

// --- ego driver ---------------------------------------------------------

async function runEgoDriver(egoBin, profile) {
  const windowsEvidence = await toWindowsPath(evidence)
  const windowsSample = samplePath ? await toWindowsPath(samplePath) : null
  const generatedConfig = {
    phase,
    uiUrl,
    apiUrl,
    evidence: windowsEvidence,
    samplePath: windowsSample,
    expectedVersion,
    profile,
    // ego 不继承启动它的 shell 环境，所以无模型模式必须随配置一起进去（#684）。
    llmEnabled,
    spaceName: `zhifan-verify-${phase}-${profile}-${Date.now()}`,
  }
  const harness = stripExports(await readFile(path.join(scriptDir, 'lib/ego.mjs'), 'utf8'))
  const journey = stripExports(await readFile(path.join(scriptDir, 'lib/journey.mjs'), 'utf8'))
  const task = [
    '// 由 drive-browser.mjs 生成，不要手改。运行在 Windows 上的 `ego-browser nodejs` 里。',
    harness,
    journey,
    `const CONFIG = ${JSON.stringify(generatedConfig, null, 2)}`,
    'const driver = await createEgoDriver(CONFIG)',
    'await driver.beginSession()',
    'await runSession(driver)',
    '',
  ].join('\n\n')

  const taskPath = path.join(repoRoot, '.logs', `ego-driver-task-${phase}.mjs`)
  const logPath = path.join(repoRoot, '.logs', `ego-driver-${phase}.log`)
  await mkdir(path.dirname(taskPath), { recursive: true })
  await writeFile(taskPath, task)
  console.log(`[drive-browser] driver=ego phase=${phase} profile=${profile} bin=${egoBin} task=${taskPath} log=${logPath}`)
  console.log(`[drive-browser] ego 证据目录（Windows 路径）：${windowsEvidence}${windowsSample ? ` sample=${windowsSample}` : ''}`)

  const chunks = []
  const child = spawn(egoBin, ['nodejs'], { stdio: ['pipe', 'pipe', 'pipe'] })
  const collect = (chunk) => {
    const text = chunk.toString('utf8')
    chunks.push(text)
    process.stdout.write(text)
  }
  child.stdout.on('data', collect)
  child.stderr.on('data', collect)
  const timer = setTimeout(() => {
    console.error(`[drive-browser] ego 超过 ${EGO_TIMEOUT_MS}ms 未结束，终止进程`)
    child.kill('SIGTERM')
  }, EGO_TIMEOUT_MS)
  child.stdin.end(task, 'utf8')
  const exitCode = await new Promise((resolve, reject) => {
    child.on('close', resolve)
    child.on('error', reject)
  })
  clearTimeout(timer)
  await writeFile(logPath, chunks.join(''))
  console.log(`[drive-browser] driver=ego exit=${exitCode} log=${logPath}`)
  if (exitCode !== 0) {
    throw new Error(`ego 驱动以退出码 ${exitCode} 结束；完整输出见 ${logPath}`)
  }
  await reportProfileEvidence(profile)
}

/**
 * 读回 ego 写的本阶段 profile 证据。缺了就报错：本阶段到底跑在哪个 profile 上
 * 无法证明，不能当成通过。文件名带阶段，所以两个阶段各自留一份，能直接比对 id。
 */
async function reportProfileEvidence(requestedProfile) {
  const file = path.join(evidence, `ego-profile-${phase}.json`)
  let record
  try {
    record = JSON.parse(await readFile(file, 'utf8'))
  } catch (error) {
    throw new Error(`ego 运行结束但没有可读的 ${file}（${error.code ?? error.message}）；本次 profile 身份无法证明`)
  }
  if (record.mode !== requestedProfile) {
    throw new Error(`profile 档位不一致：要求 ${requestedProfile}，ego 报告 ${record.mode}`)
  }
  if (requestedProfile === 'clean' && !record.id) {
    throw new Error('clean 档没有拿到专用 profileId，拒绝把默认 profile 的结果当成 clean')
  }
  const wslDir = record.dir ? await toLinuxPath(record.dir) : null
  const names = record.extensions.map((item) => `${item.name ?? item.id}${item.version ? `@${item.version}` : ''}`)
  console.log(
    `[drive-browser] profile=${record.mode} phase=${record.phase ?? phase} id=${record.id ?? '<隐式默认>'} name=${record.name} ` +
      `created=${record.created} dir=${record.dir ?? '<未解析>'}${wslDir ? ` (wsl ${wslDir})` : ''}`,
  )
  console.log(
    `[drive-browser] profile=${record.mode} 扩展 ${record.extensionCount} 个：${names.length ? names.join(' | ') : '（无）'}；` +
      `落地页节点数=${record.nodeCount ?? '<未取到>'}；来源=${record.source}`,
  )
  if (record.extensionError) console.log(`[drive-browser] profile 扩展清单不完整：${record.extensionError}`)
  if (record.cleanup) {
    console.log(`[drive-browser] profile 清理=${JSON.stringify(record.cleanup)}`)
    if (!record.cleanup.deleted) {
      console.log(`[drive-browser] WARNING: 本次建的专用 profile ${record.id} 没删掉（${record.cleanup.error ?? '原因未记录'}）`)
    }
  }
}

// --- main ---------------------------------------------------------------

async function main() {
  const requested = resolveRequestedDriver(process.argv.slice(2))
  const profile = resolveRequestedProfile(process.argv.slice(2))
  if (requested === 'playwright') {
    console.log(`[drive-browser] --profile ${profile} 只对 ego 生效；Playwright 每次新建无持久化 context`)
    await runPlaywrightDriver()
    return
  }
  const ego = await resolveEgoBin()
  // 只在真要跑 ego 时才探窗口：ego 不可用时窗口状态无意义，别拿它冒充原因。
  const window = ego.path
    ? egoWindowVerdict({
        probe: await probeEgoWindow({ execFile }),
        allowHidden: allowHiddenFromEnv(process.env.VERIFY_EGO_ALLOW_HIDDEN),
      })
    : null
  // 把窗口状态落成证据：这正是 #528 当时缺的那个数据点（进程在、管道在，但窗口不可见）。
  await mkdir(evidence, { recursive: true })
  await writeFile(
    path.join(evidence, 'ego-window.json'),
    `${JSON.stringify({ driver: 'ego', resolved: ego.path ? `version=${ego.version} bin=${ego.path}` : ego.reason, verdict: window }, null, 2)}\n`,
  )
  if (ego.path) {
    console.log(`[drive-browser] ego 选用 version=${ego.version} bin=${ego.path}`)
    if (requested === 'ego' && !window.ok) throw new Error(window.reason)
    if (window.ok) {
      console.log(`[drive-browser] ${window.note}`)
      await runEgoDriver(ego.path, profile)
      return
    }
    console.log(`[drive-browser] ego 未通过窗口前置检查，已退回 playwright 驱动；本次 PASS 不代表 ego 路径通过，profile=${profile} 也未生效`)
    await runPlaywrightDriver()
    return
  }
  if (requested === 'ego') {
    throw new Error(`BLOCKED: --driver ego 但 ego 不可用：${ego.reason}`)
  }
  console.log(`[drive-browser] ego 不可用（${ego.reason}），已退回 playwright 驱动；本次 PASS 不代表 ego 路径通过，profile=${profile} 也未生效`)
  await runPlaywrightDriver()
}

await main()
