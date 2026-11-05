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

export interface WorkspaceHostProps {
  store?: WorkspaceStore
  registry?: ViewRegistry
}

export function WorkspaceHost({ store = workspaceStore, registry = defaultViewRegistry }: WorkspaceHostProps) {
  const state = useWorkspaceState(store)

  return (
    <section
      aria-label="学习工作区"
      data-testid="workspace-host"
      data-workspace-id={state.workspaceId}
      className="flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden bg-[var(--app-bg)]"
    >
      <SplitContainer
        node={state.layout.root}
        store={store}
        registry={registry}
        focusedPaneId={state.focusedPaneId}
      />
    </section>
  )
}
