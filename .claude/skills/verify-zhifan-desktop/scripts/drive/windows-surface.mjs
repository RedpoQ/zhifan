/**
 * F-D08 Windows 真实窗口：便携产物启动 → 真实几何与渲染 →（可选）真输入链路 → 干净退出。
 *
 * Windows 上没有 WebKitWebDriver，msedgedriver 又需要一个 WebView2 从不打开的
 * DevTools 端口。这条通道改走 UIA 树（`lib/cua.mjs`），只证桌面独有的那几条：
 * 真有窗口、真在渲染、打包的前端真的进了 WebView2、进程干净退出。
 *
 * 两个子集，按「要不要借前台」切：
 *   - 默认：只读观测。点击走 UIA 模式可纯后台，但带定位的文本输入会被 Tauri 窗口类
 *     拒绝后台投递，所以输入那两条（中文落进输入框、开始学习解除禁用）连同那次
 *     前台批次整段挪到 `--with-input` 后面。默认运行不注入输入。
 *   - `--with-input`：追加输入链路，动作后把前台还回去。
 *
 * 注意默认子集不等于「不打扰」：应用显示自己的窗口时是否取走前台，实测两种结果都
 * 出现过（一次焦点留在原应用，一次落到知返）。所以只承诺「不注入输入」。
 *
 * 不在这里重复的东西，留在 Linux 通道和浏览器通道：
 *   - 学习旅程的业务链路（`material-journey` 等五个场景）
 *   - 数据根隔离：`launch_app` 不能传环境变量，设不了 `ZHIFAN_IPC_DATA_DIR`
 *   - 页内 JavaScript：`page` 工具在 Windows 上走 UIA，跑不了脚本
 */

import { existsSync } from 'node:fs'
import path from 'node:path'

import { CheckFailure, makeChecker } from '../lib/act.mjs'
import { CuaUnavailable, ensureDaemon, openDesktop, pngSignal, sampleFocus, windowsOf } from '../lib/cua.mjs'
import { repoDataFingerprint } from '../lib/run.mjs'

export const meta = {
  id: 'windows-surface',
  title: 'Windows 真实窗口：便携包启动 → 几何与像素渲染 → 干净退出（--with-input 追加中文输入驱动产品状态与前台归还）',
  //: Only the cua lane can run this; the WebKitWebDriver lane would refuse it.
  drivers: ['cua'],
  needs: [
    'cua driver binary (ZHIFAN_CUA_DRIVER)',
    'portable windows package (--package)',
    'foreground handover only under --with-input',
  ],
  providerCalls: 'none (no provider row, no key in env; the run stops at the shell surface)',
}

const TOPIC = '为什么天是蓝的'
const MIN_WINDOW = 320
// A shipped package starts its own Python worker. Until that worker answers, the
// today desk renders a starting placeholder and none of the ids below exist, so a
// read taken right after the window appears reports a cold window as a rendering
// failure. Wait for a settled surface, and treat the app's own give-up state as
// settled too: then the checks report the real reason instead of a race.
const READY_MARKERS = ['today-topic-input', '本地服务未能启动']
const READY_TIMEOUT_MS = Number(process.env.ZHIFAN_CUA_READY_MS ?? 90000)

async function waitForSettledSurface(desktop, notes) {
  const started = Date.now()
  let read = await desktop.read()
  while (Date.now() - started < READY_TIMEOUT_MS) {
    if (READY_MARKERS.some((marker) => read.tree.includes(marker))) break
    await new Promise((resolve) => setTimeout(resolve, 1000))
    read = await desktop.read()
  }
  notes.push(`settle: ${Date.now() - started}ms tree=${read.elementCount} elements`)
  return read
}

export default async function run(context) {
  const { evidence, packagePath, withInput = false, notes = [] } = context
  const { check, results } = makeChecker(evidence)

  if (!packagePath) throw new CheckFailure('no --package <portable package dir> given')
  const appPath = path.join(packagePath, 'zhifan-desktop.exe')
  const portablePython = path.join(packagePath, 'backend', '.portable-python', 'python.exe')
  check('package: 便携包带自己的解释器', existsSync(portablePython), portablePython)
  check('package: 主程序在位', existsSync(appPath), appPath)

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)

  // A leftover window from an earlier run makes every later measurement a
  // comparison against the previous run instead of against the user's desktop.
  // The driver daemon is a machine resource, not a product state. Starting it here
  // keeps a missing daemon from surfacing as FAIL on the guard's first driver call,
  // which reads like a regression instead of an environment that was not set up yet.
  try {
    await ensureDaemon()
  } catch (error) {
    if (error instanceof CuaUnavailable) throw new CheckFailure(`BLOCKED: ${error.message}`)
    throw error
  }

  const leftovers = await windowsOf('zhifan-desktop.exe')
  if (leftovers.length > 0) {
    throw new CheckFailure(
      `BLOCKED: ${leftovers.length} 知返窗口已在运行 (pid ${leftovers.map((w) => w.pid).join(', ')}); `
        + '先关掉再跑，否则焦点与几何量的是上一轮的状态',
    )
  }
  const baselineFocus = await sampleFocus()
  await evidence.writeJson('focus-baseline.json', baselineFocus)

  let desktop
  try {
    desktop = await openDesktop({ appPath })
  } catch (error) {
    if (error instanceof CuaUnavailable) {
      throw new CheckFailure(`BLOCKED: ${error.message}`)
    }
    throw error
  }
  notes.push(`launch: pid=${desktop.pid} window=${desktop.windowId} active=${desktop.launchedActive}`)

  let failure = null
  try {
    const first = await waitForSettledSurface(desktop, notes)
    check('window: 有标题', first.title.length > 0, first.title)
    check(
      'window: 真实几何而非最小化哨兵',
      (first.bounds?.width ?? 0) > MIN_WINDOW && (first.bounds?.height ?? 0) > MIN_WINDOW,
      JSON.stringify(first.bounds),
    )
    check('window: 结构完整读出', first.complete === true, `${first.elementCount} elements, complete=${first.complete}`)

    await evidence.writeText('01-window.uia.txt', first.tree)
    const signal = pngSignal(first.screenshot)
    check(
      'render: 截图像素有真实内容',
      signal.distinct >= 32,
      `${signal.distinct} distinct byte values over ${signal.bytes} raw bytes`,
    )
    await evidence.proofFrom('01-window', {
      image: first.screenshot,
      text: `${first.title}\n${JSON.stringify(first.bounds)}\n\n${first.tree}\n`,
      details: { pid: desktop.pid, windowId: desktop.windowId, distinctBytes: signal.distinct },
    })

    // The webview reports the DOM's own ids. Seeing them proves the packaged
    // frontend rendered inside WebView2, not that a window merely exists.
    check('render: 打包前端进了 WebView2', first.tree.includes('today-topic-input'), 'id=today-topic-input')
    check('render: 导航树来自 DOM', first.tree.includes('desktop-navigation'), 'id=desktop-navigation')

    // The app takes the foreground itself when it shows its hidden window, so the
    // baseline for "did the keystrokes borrow focus" is already the app by now.
    // Record both reads; a restore assertion here would compare the app to itself
    // and pass without measuring anything.
    const focusAtStart = await desktop.focus()
    await evidence.writeJson('focus-after-launch.json', focusAtStart)
    notes.push(`focus: 启动前=${baselineFocus?.name ?? '?'} 启动后=${focusAtStart?.name ?? '?'}`)

    // Everything below this line borrows the foreground, so it runs only when the
    // operator asked for it. The default run stops at the read above and leaves the
    // system focus where it found it.
    if (withInput) {
      // Click focuses the field, ctrl+a replaces whatever a previous run left, and
      // type_text delivers real keystrokes. Typing is the step the Tauri window
      // class refuses in the background, so this batch is where the foreground is
      // borrowed and returned.
      // `foreground` is explicit here because the fallback path leaves the window
      // activated, while explicit foreground delivery restores the prior foreground
      // afterwards (measured 2026-12-03). Guarding the user's desktop is the whole
      // reason this lane is acceptable on a machine someone is using.
      const batch = await desktop.steps(
        [
          { click: { role: 'edit', name: '想学的主题或问题' } },
          { hotkey: { keys: ['ctrl', 'a'] } },
          { type_text: { text: TOPIC } },
          { expect: [{ role: 'button', name: '开始学习', enabled: true }] },
        ],
        { deliveryMode: 'foreground' },
      )
      await evidence.writeJson('input-diff.json', {
        diff: batch.diff,
        counts: batch.diffCounts,
        steps: batch.payload.steps,
      })
      notes.push(`input: steps=${batch.payload.executed} diff=${JSON.stringify(batch.diffCounts)}`)

      const second = await desktop.read({ query: '想学的主题|开始学习' })
      await evidence.writeText('02-after-input.uia.txt', second.tree)
      check('input: 中文落进输入框', second.tree.includes(`value="${TOPIC}"`), TOPIC)
      check(
        'input: 产品状态跟着变（开始学习解除禁用）',
        second.tree.includes('Button "开始学习"') && !second.tree.includes('Button "开始学习" [enabled=false'),
        'button no longer reports enabled=false',
      )
      await evidence.proofFrom('02-after-input', {
        image: second.screenshot,
        text: `query projection\n\n${second.tree}\n`,
        details: { topic: TOPIC, steps: batch.payload.executed },
      })

      const focusAfter = await desktop.focus()
      await evidence.writeJson('focus-after-input.json', focusAfter)
    } else {
      // Silent absence would read as "input passed", so say it in the record.
      notes.push('input: 未运行（未给 --with-input）')
    }

    const repoDataAfter = await repoDataFingerprint()
    await evidence.writeJson('repo-data-after.json', repoDataAfter)
    check(
      'isolation: 仓库 data/ 未被这条通道改动',
      JSON.stringify(repoDataBefore) === JSON.stringify(repoDataAfter),
      'fingerprint unchanged',
    )
  } catch (error) {
    failure = error
  }

  // Close in both outcomes: a failed run must not leave a window on the desktop.
  let shutdown = null
  try {
    shutdown = await desktop.close()
  } catch (error) {
    shutdown = { closed: false, via: 'none', error: error.message }
  }
  await evidence.writeJson('shutdown.json', shutdown)
  if (!failure) {
    try {
      check('shutdown: 进程干净退出', shutdown.closed, JSON.stringify(shutdown))
    } catch (error) {
      failure = error
    }
  }
  await evidence.writeJson('checks.json', results)
  if (failure) throw failure

  notes.push('limit: launch_app 无 env 参数，数据根隔离仍由 Linux 通道负责')
  notes.push('limit: 启动是否取走前台不确定（两种结果都测到），窗口是全屏 2560x1392')
  if (withInput) {
    notes.push('limit: 点击走 UIA 模式可纯后台；带定位的文本输入被 Tauri 窗口类拒绝后台投递，必须前台')
  } else {
    notes.push('limit: 默认子集不借前台；输入链路只在 --with-input 下运行')
  }
  return {}
}
