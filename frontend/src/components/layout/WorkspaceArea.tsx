import { Link } from 'react-router-dom'

import { WorkspaceHost } from '@/components/workspace-host/WorkspaceHost'
import { appViewRegistry } from '@/components/layout/workspace-registry'
import { Button } from '@/components/ui/button'
import { OVERVIEW_PATH, UPLOAD_PATH } from '@/lib/routes'
import { useCurrentDocumentId } from '@/lib/use-current-document-id'
import { useWorkspaceState, workspaceStore } from '@/lib/workspace/workspace-store'

/**
 * 中央工作区在应用壳里的唯一挂载点。
 *
 * - `WorkspaceHost` 只挂一次：切到别的导航时整块隐藏而不是卸载，标签、分屏与
 *   各视图的可恢复状态留在 `workspaceStore`（模块级单例）里，切回来即恢复；
 * - 注册表由 {@link appViewRegistry} 提供（七类内容全部登记，未接入的显示占位）；
 * - 工作区为空时给出可执行入口，而不是让用户对着一个空分区猜下一步。
 */
export function WorkspaceArea() {
  const currentDocumentId = useCurrentDocumentId()
  const state = useWorkspaceState(workspaceStore)
  const openTabs = Object.values(state.layout.panes).reduce((total, pane) => total + pane.tabs.length, 0)

  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-3 p-3">
      {openTabs === 0 ? (
        <section aria-label="学习入口" className="rounded-2xl border border-[var(--border)] bg-[var(--panel-bg)] px-5 py-4">
          <p className="text-sm font-semibold text-[var(--ink)]">工作区还空着</p>
          <p className="mt-1 text-sm leading-6 text-[var(--secondary)]">
            从资料、笔记或复习进入的内容会出现在这里；分屏、标签与草稿在切换导航后保留。
          </p>
          <div className="mt-3 flex flex-wrap gap-2">
            {currentDocumentId ? (
              <Button asChild>
                <Link to={`/analysis/${encodeURIComponent(currentDocumentId)}`}>继续当前资料</Link>
              </Button>
            ) : null}
            <Button asChild variant={currentDocumentId ? 'ghost' : 'default'}>
              <Link to={UPLOAD_PATH}>导入资料</Link>
            </Button>
            <Button asChild variant="ghost"><Link to="/notes">打开笔记</Link></Button>
            <Button asChild variant="ghost"><Link to={OVERVIEW_PATH}>返回概览</Link></Button>
          </div>
        </section>
      ) : null}
      <WorkspaceHost registry={appViewRegistry} />
    </div>
  )
}
