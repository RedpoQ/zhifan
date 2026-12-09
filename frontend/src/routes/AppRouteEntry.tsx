import { useEffect, useState } from 'react'
import { useRoutes } from 'react-router-dom'

// 桌面壳判定只有一处：`desktop-api.ts` 的 `isDesktopMode()`（= `desktop-client` 的
// `isDesktopShell()`，读宿主注入的 `mygo` 运行时）。不要在这里自己探测全局标记——
// `__TAURI__` 在 Go 宿主里根本不存在，那样写的结果是桌面窗口永远走浏览器路由，
// 启动门与就绪界面都不挂载（#658）。
import { isDesktopMode } from '@/lib/desktop-api'
import { createAppRoutes } from '@/routes/app-routes'
import { DesktopPage, LazyRoute } from '@/routes/lazy-pages'

/**
 * 首帧之后重问宿主形态的时间表（毫秒）。
 *
 * 宿主用 WebView2 的 document-created 脚本注入 `window.mygo`，但它**不保证**注入
 * 一定早于 bundle 的模块求值：`#657` 的真机现象就是 `window.mygo` 在模块求值时还是
 * `undefined`，一次求值的模块常量于是把壳固定成「浏览器」。
 *
 * 页面拿不到「宿主已就绪」的事件，所以这里按时间表有限地重问几次：壳里会在注入到位
 * 的那一刻切到桌面路由；浏览器里的答案永远是 `false`，树不变，只多几次 `undefined`
 * 判断。不无限轮询——那会在每个浏览器页面上留一个常驻定时器。
 */
const SHELL_PROBE_DELAYS_MS = [0, 16, 50, 100, 250, 500] as const

export interface AppRouteEntryProps {
  /** 断言用的注入点；不给就看 `desktop-api.ts` 的实时答案。 */
  desktopShell?: boolean
}

/**
 * 路由表入口：整个应用只有一个顶层路由，宿主形态在**渲染时**判定。
 *
 * - 桌面壳：整窗交给 `DesktopPage`，它的 `AppStartupGate` 负责「启动门 → 后端就绪
 *   → 工作台」；深链接仍由 `DesktopPage` 内部的 `useRoutes(createAppRoutes())` 解析。
 * - 浏览器（B11 后备）：挂同一张 `createAppRoutes()`，行为与迁移前一致。
 *
 * 判定不接受「模块级常量」：`desktop-api.ts` 的 `isDesktopMode()` 就是为此改成
 * 调用时求值的（#657），路由这里是同一个坑。
 */
export function AppRouteEntry({ desktopShell }: AppRouteEntryProps = {}) {
  const forced = desktopShell !== undefined
  const [shell, setShell] = useState(() => desktopShell ?? isDesktopMode())

  useEffect(() => {
    if (forced || shell) return
    let cancelled = false
    const timers = SHELL_PROBE_DELAYS_MS.map((delay) =>
      window.setTimeout(() => {
        if (!cancelled && isDesktopMode()) setShell(true)
      }, delay),
    )
    return () => {
      cancelled = true
      for (const timer of timers) window.clearTimeout(timer)
    }
  }, [forced, shell])

  return shell ? <LazyRoute><DesktopPage /></LazyRoute> : <BrowserRoutes />
}

/** 浏览器后备（B11）：与迁移前同一张路由表、同一条匹配路径。 */
function BrowserRoutes() {
  return useRoutes(createAppRoutes())
}
