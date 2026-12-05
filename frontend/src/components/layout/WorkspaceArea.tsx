import { Link, useLocation } from 'react-router-dom'

import { WorkspaceHost } from '@/components/workspace-host/WorkspaceHost'
import { WorkspaceSyncStatus } from '@/components/workspace-host/WorkspaceSyncStatus'
import { appViewRegistry } from '@/components/layout/workspace-registry'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { UPLOAD_PATH, WORKSPACE_PATH, isWorkspacePath, pageTitleForPath } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import type { WorkspacePersistenceStatus } from '@/lib/workspace/workspace-persistence'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * 中央工作区在应用壳里的唯一挂载点。
 *
 * - `WorkspaceHost` 只挂一次：切到别的导航时整块隐藏而不是卸载，标签、分屏与
 *   各视图的可恢复状态留在 `workspaceStore`（模块级单例）里，切回来即恢复；
 * - 注册表由 {@link appViewRegistry} 提供（内容类型全部登记，未接入的显示占位）；
 * - 工作区为空时给出可执行入口，而不是让用户对着一个空分区猜下一步；
 * - **标签条的位置由挂载方决定**：单分区时 `AppShell` 把它画进中央顶栏，这里
 *   收到的 `hoistTabs` 为真，`WorkspaceHost` 就不再在卡片里重复画一条（同一份判定
 *   只有 `lib/chrome/topbar-tabs.ts` 一处）；
 * - **页面级 `h1` 归这里，但只留在无障碍树里**（`sr-only`）：`/learning` 既没有
 *   顶栏页面名、也没有别处的页面标题，去掉它屏幕阅读器就没有标题可跳；而画出来的
 *   30px 大标题加一句说明，就是标签条之上多出来的第四层横条。横条精简（方案 A）
 *   之后只保留标签条 + 一行上下文：标题**不画**、名字仍然只来自
 *   `lib/routes` 的 `ROUTE_TITLES`，位置仍在空状态卡与工作区之前（与其他路径的
 *   隐藏工作区不产生第二个 `h1`）。说明行整句删除——它是装饰，不是信息。
 * - **布局同步状态也画在这里**：冲突/保存失败是工作区布局自己的事，所以控件就贴在
 *   工作区顶上，由 `WorkspaceSyncStatus` 唯一渲染。状态与决策都从挂载方（`AppShell`
 *   实例化的持久化控制器）传进来，本组件不订阅、不判断、不重试（§2.2「组件」行）。
 */
export type WorkspaceAreaProps = {
  hoistTabs?: boolean
  /** `null`/`undefined` = 没有接线（独立挂载的工作区），此时不渲染任何同步控件。 */
  syncStatus?: WorkspacePersistenceStatus | null
  onKeepLocalLayout?: () => void
  onUseRemoteLayout?: () => void
  onRetrySave?: () => void
}

export function WorkspaceArea({
  hoistTabs = false,
  syncStatus = null,
  onKeepLocalLayout,
  onUseRemoteLayout,
  onRetrySave,
}: WorkspaceAreaProps = {}) {
  const currentDocumentId = useCurrentDocumentId()
  const state = useWorkspaceState(workspaceStore)
  const paneCount = Object.keys(state.layout.panes).length
  const openTabs = Object.values(state.layout.panes).reduce((total, pane) => total + pane.tabs.length, 0)
  const isSingleEmptyPane = openTabs === 0 && paneCount === 1
  const showsWorkspace = isWorkspacePath(useLocation().pathname)

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 p-3">
      {syncStatus ? (
        <WorkspaceSyncStatus
          status={syncStatus}
          onKeepLocal={onKeepLocalLayout}
          onUseRemote={onUseRemoteLayout}
          onRetry={onRetrySave}
        />
      ) : null}
      {showsWorkspace ? <h1 className="sr-only">{pageTitleForPath(WORKSPACE_PATH)}</h1> : null}
      {isSingleEmptyPane ? (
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
              <Button asChild variant="ghost"><Link to='/'>返回首页</Link></Button>
            </>
          }
        />
      ) : null}
      <WorkspaceHost registry={appViewRegistry} hoistTabs={hoistTabs} hideEmptyPane={isSingleEmptyPane} />
    </div>
  )
}
