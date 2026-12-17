import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AppRouteEntry } from '@/routes/AppRouteEntry'

/**
 * 桌面路由接通的契约（#658 + #657）。
 *
 * Go 宿主不注入 `__TAURI__`，所以路由表不能用全局标记判断宿主形态。唯一判定是
 * `desktop-api.ts` 的 `isDesktopMode()`（= `desktop-client` 的 `isDesktopShell()`），
 * 而且必须是**调用时**求值：`window.mygo` 在 bundle 模块求值时可能还没注入（#657
 * 真机发现），一次求值的常量会把壳固定成浏览器。
 *
 * 本文件锁住两件机器能查的事：判定同源（不再探测 `__TAURI__`、判定走 desktop-api、
 * 不在模块级求值），以及两条分支真的挂不同的树（壳 → 启动门；浏览器 → 应用路由表）。
 *
 * 「启动门 → 就绪 → 工作台」的真窗口证据不在这里，见
 * `desktop/scripts/smoke-windows.ps1` 与 `docs/DESKTOP_VERIFICATION.md` §3.2。
 */

const ROUTES_SOURCE = [
  readFileSync(join(__dirname, 'index.tsx'), 'utf-8'),
  readFileSync(join(__dirname, 'AppRouteEntry.tsx'), 'utf-8'),
].join('\n')
// 提升到 `vi.mock` 工厂之前：工厂在这个文件的 import 阶段就会执行。
const state = vi.hoisted(() => ({ shellMode: false }))

vi.mock('@/lib/version', () => ({
  APP_VERSION: 'v-test',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v-test',
}))

/**
 * `AppStartupGate` 读宿主的后端状态。这里让它永远不落定：门就停在 initializing，
 * 测试断言的是「门挂上了」而不是「门开了」（后者要真宿主，见上面的指针）。
 */
vi.mock('@/lib/desktop-api', () => ({
  isDesktopMode: () => state.shellMode,
  getBackendStatus: () => new Promise(() => {}),
  startBackend: () => Promise.resolve('测试桩：后端由开发进程托管'),
  recordFrontendSettled: () => Promise.resolve(),
  recordWorkspaceVisible: () => Promise.resolve(),
}))

beforeEach(() => {
  state.shellMode = false
})

describe('路由表的宿主判定同源于 desktop-api 且是调用时求值', () => {
  it('不再自己探测残留的 Tauri 全局标记', () => {
    // #658 的缺陷写法；注释里提到这个名字不算，探测才算。
    expect(ROUTES_SOURCE).not.toMatch(/(['"`])__TAURI__\1\s+in\s+window/)
    expect(ROUTES_SOURCE).not.toMatch(/\bwindow\.__TAURI__/)
  })

  it('判定来自 desktop-api，而不是本文件自己的全局探测', () => {
    expect(ROUTES_SOURCE).toContain("from '@/lib/desktop-api'")
    expect(ROUTES_SOURCE).toContain('isDesktopMode()')
    // 模块级常量就是 #657 的坑：求值那一刻 mygo 可能还没到。
    expect(ROUTES_SOURCE).not.toMatch(/^const\s+\w+\s*=\s*isDesktopMode\(\)/m)
  })
})

describe('桌面壳：整窗交给 DesktopPage 的启动门', () => {
  it('渲染启动门，而不是浏览器路由表', async () => {
    render(
      <MemoryRouter initialEntries={['/study/doc-1']}>
        <AppRouteEntry desktopShell />
      </MemoryRouter>,
    )

    const gate = await screen.findByTestId('desktop-startup-gate')
    expect(gate).toHaveAttribute('data-state', 'initializing')
    // 门在的时候应用路由表还没渲染：启动门拥有「就绪前」这一屏。
    expect(screen.queryByTestId('today-quick-start')).toBeNull()
  })
})

describe('浏览器：B11 后备路由表不变', () => {
  it('挂应用自己的路由表，没有启动门', async () => {
    render(
      <MemoryRouter initialEntries={['/study/doc-1']}>
        <AppRouteEntry desktopShell={false} />
      </MemoryRouter>,
    )

    // 命中的是应用路由表里的懒加载页：它的骨架屏文案只出现在 `LazyRoute` 的
    // fallback 里，桌面入口不会渲染它。
    const fallback = await screen.findByTestId('route-fallback')
    expect(fallback).toHaveTextContent('正在加载页面…')
    expect(fallback.querySelectorAll('.motion-safe\\:animate-pulse').length).toBeGreaterThanOrEqual(4)
    expect(screen.queryByTestId('desktop-startup-gate')).toBeNull()
  })
})

describe('宿主形态只能在渲染时知道', () => {
  it('没有注入答案时读 desktop-api 的实时结论', async () => {
    state.shellMode = true
    render(
      <MemoryRouter initialEntries={['/']}>
        <AppRouteEntry />
      </MemoryRouter>,
    )

    expect(await screen.findByTestId('desktop-startup-gate')).toBeInTheDocument()
  })
})
