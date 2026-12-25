import { useRoutes } from 'react-router-dom'

import { AppStartupGate } from '@/components/desktop/AppStartupGate'
import { createAppRoutes } from '@/routes'

/**
 * Tauri 窗口的唯一入口：启动门负责等待本地服务，就绪后直接渲染当前路由。
 * 不再有启动台视图，因此深链接（如 /study/:id）直接进入对应页面。
 */
export function DesktopPage() {
  const appElement = useRoutes(createAppRoutes())

  return <AppStartupGate>{appElement}</AppStartupGate>
}
