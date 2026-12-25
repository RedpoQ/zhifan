/**
 * 「内容标签条是否上移到外壳顶栏」的**唯一判定**。
 *
 * 只有**单分区**工作区才把标签条放进中央顶栏（参考图：一行 chrome 里左端产品
 * 入口、中间内容标签 + ＋、右端 Agent 恢复入口）。分屏 ≥2 个分区时每个分区
 * 都必须有自己的标签条与内容边界，顶栏不再重复画一份。
 *
 * 这条规则只写在这里，调用点有两处、实现只有一份：
 * - `AppShell` 用它决定顶栏中间那一行是否渲染 `TabStrip`；
 * - 同一份结果以 `hoistTabs` 属性向下传给 `PaneView`，分区自己就不再画第二条。
 *
 * 为什么是属性而不是让 `PaneView` 自己再调一次：`WorkspaceHost`/`PaneView` 也被
 * 单独挂载（测试宿主、将来的内嵌宿主），那种宿主上方没有顶栏，标签条必须留在
 * 分区里。判定的**输入**（是否显示工作区、是否单分区）由挂载方持有，所以由挂载方
 * 算一次再传下来，两个组件不会各算一遍、也不会算得不一致。
 */

import { countPanes, type WorkspaceLayout } from '@/lib/workspace/layout'

export function hoistsTabStrip(layout: WorkspaceLayout): boolean {
  return countPanes(layout) === 1
}
