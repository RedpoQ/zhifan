/**
 * 中央工作台的三视图切换器（#216 S1）。
 *
 * 唯一职责：把「当前视图」渲染成一组标签，并在点击时回调。视图的顺序、编号、
 * 文案与快捷键数字**不在这里定义**（`lib/study-thread/workbench-view.ts` 是唯一所有者）。
 *
 * `导图` 是占位入口：可缩放全景导图归「学习闭环 C」，这里不放一个点了没反应的
 * 按钮——它是 disabled 的，并且悬停提示说明原因。
 */
import { GitBranch } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { Icon } from '@/components/ui/icon'
import { formatPlatformShortcut } from '@/lib/chrome/shell-layout'
import {
  WORKBENCH_VIEWS,
  viewShortcutKey,
  viewTitle,
  type WorkbenchViewId,
} from '@/lib/study-thread/workbench-view'

export const MAP_VIEW_UNAVAILABLE_HINT = '导图在「学习闭环 C」提供，当前版本还没有这个入口。'

export function WorkbenchViewBar({
  active,
  onSelect,
  statuses,
}: {
  active: WorkbenchViewId
  onSelect: (view: WorkbenchViewId) => void
  /**
   * 每个视图的内容状态词（「已就绪」「未写」…）。相位与文案的唯一所有者仍是
   * `lib/study-thread/pane-content-state.ts`；这里只负责显示，没有内容状态时
   * 不造一个「就绪」出来。
   */
  statuses?: Partial<Record<WorkbenchViewId, { text: string; phase: string }>>
}) {
  return (
    <div
      className="flex min-w-0 items-center gap-1 overflow-x-auto rounded-control bg-[var(--surface-soft)] p-1"
      role="tablist"
      aria-label="学习视图切换"
    >
      {WORKBENCH_VIEWS.map((spec) => {
        const selected = spec.id === active
        const shortcut = formatPlatformShortcut(viewShortcutKey(spec))
        const status = statuses?.[spec.id]
        return (
          <button
            key={spec.id}
            type="button"
            role="tab"
            aria-selected={selected}
            aria-keyshortcuts={`Control+${viewShortcutKey(spec)} Meta+${viewShortcutKey(spec)}`}
            aria-describedby={status ? `workbench-view-status-${spec.id}` : undefined}
            title={`${viewTitle(spec)}（${shortcut}）`}
            data-testid={`workbench-view-${spec.id}`}
            onClick={() => onSelect(spec.id)}
            className={`min-h-8 shrink-0 whitespace-nowrap rounded-control px-3 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] ${
              selected
                ? 'bg-[var(--panel-bg)] font-medium text-[var(--ink)]'
                : 'text-[var(--secondary)] hover:bg-[var(--state-hover)]'
            }`}
          >
            <span>{viewTitle(spec)}</span>
            {/* 状态词与视图名之间留一个空格：不然屏幕阅读器读成「坑点笔记已保存」。 */}
            {status && ' '}
            {status && (
              <span
                id={`workbench-view-status-${spec.id}`}
                data-testid={`workbench-view-status-${spec.id}`}
                data-state={status.phase}
                className="ml-1 whitespace-nowrap text-[var(--muted)]"
              >
                {status.text}
              </span>
            )}
          </button>
        )
      })}
      <Button
        type="button"
        variant="ghost"
        disabled
        title={MAP_VIEW_UNAVAILABLE_HINT}
        data-testid="workbench-view-map"
        className="h-8 min-h-8 shrink-0 gap-1 whitespace-nowrap px-3 text-xs"
      >
        <Icon icon={GitBranch} className="h-4 w-4" />
        导图
      </Button>
    </div>
  )
}
