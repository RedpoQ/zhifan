/**
 * 工作区宿主：一个 split tree + 内容注册表。
 *
 * 目前**未挂载**到 AppShell（挂载点归 W0，见 `DESKTOP_V1_CONTRACTS.md` §4）。
 * 本文件只负责：订阅 store、渲染 split tree、把注册表向下传递。
 * 视图可以卸载，布局与可恢复状态留在 store（计划 §6.2）。
 */

import { SplitContainer } from './SplitContainer'
import { defaultViewRegistry, type ViewRegistry } from './registry'
import { useWorkspaceState, workspaceStore, type WorkspaceStore } from '@/lib/workspace/workspace-store'
import { workspaceAdapterIndex, type AdapterIndex } from '@/lib/workspace/view-adapter'

export interface WorkspaceHostProps {
  store?: WorkspaceStore
  registry?: ViewRegistry
  /**
   * 视图适配器索引。上下文面板（`ContextComposer`）必须拿到同一份索引，
   * 所以挂载方把它同时传给两者；默认用模块级索引。
   */
  adapterIndex?: AdapterIndex
  /**
   * 标签条已经在挂载方的顶栏里（单分区时的外壳顶栏）。为真时各分区不再重复画
   * 自己那一条；这个值由挂载方用 `lib/chrome/topbar-tabs.ts` 判定后传入。
   */
  hoistTabs?: boolean
  /** 挂载方已在外层渲染工作区空态时，隐藏单分区空占位框避免双重空态堆叠。 */
  hideEmptyPane?: boolean
}

export function WorkspaceHost({
  store = workspaceStore,
  registry = defaultViewRegistry,
  adapterIndex = workspaceAdapterIndex,
  hoistTabs = false,
  hideEmptyPane = false,
}: WorkspaceHostProps) {
  const state = useWorkspaceState(store)

  return (
    <section
      aria-label="学习工作区"
      data-testid="workspace-host"
      data-workspace-id={state.workspaceId}
      className={
        hideEmptyPane
          ? 'hidden'
          : 'flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-[var(--app-bg)]'
      }
    >
      <SplitContainer
        node={state.layout.root}
        store={store}
        registry={registry}
        focusedPaneId={state.focusedPaneId}
        adapterIndex={adapterIndex}
        hoistTabs={hoistTabs}
      />
    </section>
  )
}
