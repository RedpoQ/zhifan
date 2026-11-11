import { Link, useLocation } from 'react-router-dom'

import { WorkspaceHost } from '@/components/workspace-host/WorkspaceHost'
import { appViewRegistry } from '@/components/layout/workspace-registry'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { PageHeader } from '@/components/ui/page-header'
import { OVERVIEW_PATH, UPLOAD_PATH, WORKSPACE_PATH, isWorkspacePath, pageTitleForPath } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * 中央工作区在应用壳里的唯一挂载点。
 *
 * - `WorkspaceHost` 只挂一次：切到别的导航时整块隐藏而不是卸载，标签、分屏与
 *   各视图的可恢复状态留在 `workspaceStore`（模块级单例）里，切回来即恢复；
 * - 注册表由 {@link appViewRegistry} 提供（七类内容全部登记，未接入的显示占位）；
 * - 工作区为空时给出可执行入口，而不是让用户对着一个空分区猜下一步；
 * - **页面级 `h1` 归这里**（之前 `/learning` 既没有顶栏页面名、也没有页面标题）：
 *   标题只在本路径渲染（其他路径整块隐藏，不往隐藏 DOM 里塞第二个 `h1`），
 *   位置在空状态卡与工作区**之前**，不是第二个吸顶栏，也不是 `AgentDock` 的
 *   「当前页面」那条位置提示的副本：名字仍然只来自 `lib/routes` 的 `ROUTE_TITLES`。
 */
export function WorkspaceArea() {
  const currentDocumentId = useCurrentDocumentId()
  const state = useWorkspaceState(workspaceStore)
  const openTabs = Object.values(state.layout.panes).reduce((total, pane) => total + pane.tabs.length, 0)
  const showsWorkspace = isWorkspacePath(useLocation().pathname)

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 p-3">
      {showsWorkspace ? (
        <PageHeader
          className="shrink-0"
          title={pageTitleForPath(WORKSPACE_PATH)}
          description="资料、笔记与复习内容都在这里以标签打开，可以左右分屏。"
        />
      ) : null}
      {openTabs === 0 ? (
        <EmptyState
          label="学习入口"
          title="工作区还空着"
          description="从资料、笔记或复习进入的内容会出现在这里；分屏、标签与草稿在切换导航后保留。"
          actions={
            <>
              {currentDocumentId ? (
                <Button asChild variant="primary">
                  <Link to={`/analysis/${encodeURIComponent(currentDocumentId)}`}>继续当前资料</Link>
                </Button>
              ) : null}
              <Button asChild variant={currentDocumentId ? 'ghost' : 'default'}>
                <Link to={UPLOAD_PATH}>导入资料</Link>
              </Button>
              <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
              <Button asChild variant="ghost"><Link to={OVERVIEW_PATH}>返回概览</Link></Button>
            </>
          }
        />
      ) : null}
      <WorkspaceHost registry={appViewRegistry} />
    </div>
  )
}
