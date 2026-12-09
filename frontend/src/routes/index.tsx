import { createBrowserRouter } from 'react-router-dom'

import { AppRouteEntry } from '@/routes/AppRouteEntry'

// 路由表的导出面留在 `@/routes`：`DesktopPage` 与路由测试都从这里取
// `createAppRoutes`，表本身在 `./app-routes`，宿主判定在 `./AppRouteEntry`。
export { createAppRoutes } from '@/routes/app-routes'

/** 应用启动时使用的路由表：一个 catch-all，宿主形态由 `AppRouteEntry` 在渲染时决定。 */
export const router = createBrowserRouter([{ path: '*', element: <AppRouteEntry /> }])
