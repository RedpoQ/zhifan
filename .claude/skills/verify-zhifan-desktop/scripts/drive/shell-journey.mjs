/**
 * F-D07 桌面壳自身（#335）：
 * 1) 改窗口尺寸/位置 → 检查真实持久化 `<run>/home/.zhifan/window-state.json` → 重启 → 窗口几何恢复；
 * 2) 设置页「运行与诊断」→ 读取真实磁盘诊断日志事件 → 清除 → UI 与磁盘文件归零；
 * 3) 窗口失焦（`data-window-focused="false"`）只弱化壳层边框/对比度，正文区不降不透明度，再恢复聚焦；
 * 4) 系统托盘经源码核实不存在，标「不适用」。
 */

import { existsSync } from 'node:fs'
import { readdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'

import {
  clickByText,
  makeChecker,
  restartApp,
  textOf,
  waitForSelector,
  waitForText,
  waitForUrl,
} from '../lib/act.mjs'
import { createAppSession, repoDataFingerprint } from '../lib/run.mjs'
import { waitFor } from '../lib/w3c.mjs'

export const meta = {
  id: 'shell-journey',
  title: '桌面壳：窗口状态持久化与重启恢复 → 设置诊断日志读取与清除 → 失焦仅对比度衰减（无托盘）',
  needs: ['unbundled desktop build', 'backend/.venv', 'WebKitWebDriver'],
  providerCalls: 'none (isolated data root, no provider row, no key in env)',
}

const TARGET_RECT = { x: 110, y: 80, width: 1024, height: 700 }

export default async function run(context) {
  const { state, runDir, evidence } = context
  let { session } = context
  const { check, results } = makeChecker(evidence)

  const repoDataBefore = await repoDataFingerprint()
  await evidence.writeJson('repo-data-before.json', repoDataBefore)
  await evidence.counts('before')

  const windowStatePath = path.join(runDir, 'home/.zhifan/window-state.json')
  const logsDir = path.join(runDir, 'home/.local/share/com.zhifan.desktop/logs')
  const logFile = path.join(logsDir, 'zhifan-desktop.log')

  // ---------------------------------------------------------------- 1. 首页就绪 & 初始窗口几何
  const homeUrl = await session.getUrl()
  check('app-url-is-tauri', homeUrl.startsWith('tauri://localhost'), `url=${homeUrl}`)
  await waitForText(session, '今日学习台')

  const initialRect = await session.getWindowRect()
  await evidence.writeJson('window-rect-initial.json', initialRect)
  const initialSaved = existsSync(windowStatePath)
    ? JSON.parse(await readFile(windowStatePath, 'utf8'))
    : null
  await evidence.writeJson('window-state-initial.json', initialSaved)

  // ---------------------------------------------------------------- 2. 改窗口尺寸与位置 → 持久化 → 重启恢复
  await session.command('POST', '/window/rect', TARGET_RECT)

  const savedBefore = await waitFor(async () => {
    if (!existsSync(windowStatePath)) return null
    try {
      const parsed = JSON.parse(await readFile(windowStatePath, 'utf8'))
      if (typeof parsed.width !== 'number' || typeof parsed.height !== 'number') return null
      // 必须等到相对初始窗口状态发生真实更新，避免读到启动时的旧文件。
      if (
        initialSaved &&
        parsed.width === initialSaved.width &&
        parsed.height === initialSaved.height
      ) {
        return null
      }
      return parsed
    } catch {
      return null
    }
  }, { timeoutMs: 8000, intervalMs: 250, label: 'window-state.json updated after resize/move' })
  await evidence.writeJson('window-state-before-restart.json', savedBefore)

  const rectBeforeRestart = await session.getWindowRect()
  await evidence.writeJson('window-rect-before-restart.json', rectBeforeRestart)

  check(
    'window-state-updated-on-resize',
    savedBefore.version >= 2 &&
      savedBefore.width === TARGET_RECT.width &&
      savedBefore.height === TARGET_RECT.height &&
      (!initialSaved || (savedBefore.width < initialSaved.width && savedBefore.height < initialSaved.height)),
    `initialSaved=${JSON.stringify(initialSaved)} savedBefore=${JSON.stringify(savedBefore)}`,
  )
  await evidence.proof(session, 'window-resized', { rectBeforeRestart, savedBefore })

  const restarted = await restartApp({
    session,
    port: state.port,
    runDir,
    createAppSession,
  })
  session = restarted.session
  context.session = session
  await waitForText(session, '今日学习台')

  const savedAfter = JSON.parse(await readFile(windowStatePath, 'utf8'))
  await evidence.writeJson('window-state-after-restart.json', savedAfter)
  const rectAfterRestart = await session.getWindowRect()
  await evidence.writeJson('window-rect-after-restart.json', rectAfterRestart)
  const csdDrift = {
    dw: savedAfter.width - savedBefore.width,
    dh: savedAfter.height - savedBefore.height,
  }

  check(
    'window-restored-from-persisted-state',
    rectAfterRestart.width === savedBefore.width &&
      rectAfterRestart.height === savedBefore.height &&
      rectAfterRestart.width < initialRect.width &&
      rectAfterRestart.height < initialRect.height,
    `savedBefore=${JSON.stringify(savedBefore)} rectAfter=${JSON.stringify(rectAfterRestart)} initialRect=${JSON.stringify(initialRect)}`,
  )
  check(
    'window-state-after-restart-valid',
    savedAfter.version >= 2 &&
      savedAfter.width === TARGET_RECT.width &&
      savedAfter.height === TARGET_RECT.height &&
      csdDrift.dw === 0 &&
      csdDrift.dh === 0,
    `savedAfter=${JSON.stringify(savedAfter)} csdDrift=${JSON.stringify(csdDrift)}`,
  )
  await evidence.proof(session, 'window-restored-after-restart', { rectAfterRestart, savedAfter, csdDrift })

  // ---------------------------------------------------------------- 3. 设置 → 运行与诊断：读取真实日志并清除
  await session.click(await waitForSelector(session, 'a[href="/settings"]'))
  await waitForUrl(session, '/settings')
  await session.click(await waitForSelector(session, '[data-settings-section="settings-service"]'))
  const diagSection = await waitForSelector(session, '[data-testid="local-service-diagnostics"]')

  const statusBadge = await waitForSelector(session, '[data-testid="local-service-status-badge"]')
  await waitFor(async () => {
    const label = await textOf(session, statusBadge)
    return label.includes('运行中') ? label : null
  }, { label: 'local service badge 运行中' })

  await session.click(await waitForSelector(session, '[data-testid="local-service-diagnostics"] summary'))
  await waitFor(async () => {
    const text = await textOf(session, diagSection)
    return text.includes('当前保留') ? text : null
  }, { label: 'diagnostic log file count loaded' })

  // 先核对并保留清除前的真实磁盘日志副本
  check('diagnostic-log-exists-on-disk', existsSync(logFile), logFile)
  const rawLog = await readFile(logFile, 'utf8')
  await writeFile(path.join(evidence.dir, 'app-diagnostics-before-clear.log'), rawLog)
  check(
    'diagnostic-log-has-real-events',
    rawLog.includes('process.start') && rawLog.includes('backend.autostart.finished ok=true'),
    `lines=${rawLog.trim().split('\n').length}`,
  )

  const diagTextBefore = await textOf(session, diagSection)
  check(
    'diagnostics-ui-shows-isolated-dir-and-files',
    diagTextBefore.includes(logsDir) && !diagTextBefore.includes('当前保留 0 个文件'),
    `dir=${logsDir}`,
  )
  await evidence.proof(session, 'diagnostics-before-clear')

  await clickByText(session, '清除诊断日志', { selector: '[data-testid="local-service-diagnostics"] button' })
  await waitFor(async () => {
    const text = await textOf(session, diagSection)
    return text.includes('已清除') && text.includes('当前保留 0 个文件') ? text : null
  }, { label: 'diagnostics cleared confirmation' })

  const remainingLogFiles = existsSync(logsDir)
    ? (await readdir(logsDir)).filter((name) => /^zhifan-desktop.*\.log$/.test(name))
    : []
  check('diagnostic-log-files-deleted-from-disk', remainingLogFiles.length === 0, `files=${JSON.stringify(remainingLogFiles)}`)
  await evidence.proof(session, 'diagnostics-after-clear')

  // ---------------------------------------------------------------- 4. 窗口失焦（data-window-focused="false"）仅衰减壳层对比度，正文可读性不受损
  await session.click(await waitForSelector(session, '[data-testid="settings-back-to-workspace"]'))
  await waitForUrl(session, 'tauri://localhost/')
  await waitForSelector(session, '.app-shell[data-window-focused="true"]')

  const readFocusMetrics = async () => session.executeSync(`
    const shell = document.querySelector('.app-shell');
    const sidebar = document.querySelector('.shell-sidebar');
    const topbar = document.querySelector('[data-testid="shell-topbar"]');
    const main = document.querySelector('#main-content');
    return {
      focused: shell ? shell.getAttribute('data-window-focused') : null,
      sidebarOpacity: sidebar ? Number.parseFloat(getComputedStyle(sidebar).opacity) : null,
      topbarOpacity: topbar ? Number.parseFloat(getComputedStyle(topbar).opacity) : null,
      mainOpacity: main ? Number.parseFloat(getComputedStyle(main).opacity) : null,
    };
  `)

  const focusedMetrics = await readFocusMetrics()
  check(
    'window-focused-initial-full-opacity',
    focusedMetrics.focused === 'true' &&
      focusedMetrics.sidebarOpacity === 1 &&
      focusedMetrics.topbarOpacity === 1 &&
      focusedMetrics.mainOpacity === 1,
    JSON.stringify(focusedMetrics),
  )

  await session.executeSync('window.dispatchEvent(new Event("blur"));')
  await new Promise((resolve) => setTimeout(resolve, 300))
  const blurredMetrics = await readFocusMetrics()
  check(
    'window-blur-attenuates-chrome-only',
    blurredMetrics.focused === 'false' &&
      blurredMetrics.sidebarOpacity < 0.9 &&
      blurredMetrics.topbarOpacity < 0.9 &&
      blurredMetrics.mainOpacity === 1,
    JSON.stringify(blurredMetrics),
  )
  await evidence.proof(session, 'window-blurred', blurredMetrics)

  await session.executeSync('window.dispatchEvent(new Event("focus"));')
  await new Promise((resolve) => setTimeout(resolve, 300))
  const refocusedMetrics = await readFocusMetrics()
  check(
    'window-refocus-restores-full-opacity',
    refocusedMetrics.focused === 'true' &&
      refocusedMetrics.sidebarOpacity === 1 &&
      refocusedMetrics.topbarOpacity === 1 &&
      refocusedMetrics.mainOpacity === 1,
    JSON.stringify(refocusedMetrics),
  )
  await evidence.proof(session, 'window-refocused', refocusedMetrics)

  // ---------------------------------------------------------------- 5. 隔离收尾
  const repoDataAfter = await repoDataFingerprint()
  await evidence.writeJson('repo-data-after.json', repoDataAfter)
  check(
    'repo-data-untouched',
    repoDataAfter.digest === repoDataBefore.digest,
    `before=${repoDataBefore.digest.slice(0, 12)} after=${repoDataAfter.digest.slice(0, 12)}`,
  )

  const countsAfter = await evidence.counts('after')
  check('no-provider-calls-in-run', countsAfter.provider_calls === 0, `provider_calls=${countsAfter.provider_calls}`)
  await evidence.writeJson('checks.json', results)

  return {
    notes: [
      `savedBefore=${JSON.stringify(savedBefore)}`,
      `savedAfter=${JSON.stringify(savedAfter)}`,
      `csdDrift=${JSON.stringify(csdDrift)}`,
      `blurredMetrics=${JSON.stringify(blurredMetrics)}`,
      `proofs=${evidence.proofs.length}`,
      'tray: 不适用（Cargo.toml 与 src-tauri/src 未启用托盘）',
      'model: none (provider_calls=0)',
    ],
    facts: { savedBefore, savedAfter, csdDrift, rectBeforeRestart, rectAfterRestart, blurredMetrics },
  }
}
