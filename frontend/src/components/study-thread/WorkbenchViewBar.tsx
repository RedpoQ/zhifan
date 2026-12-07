/**
 * 中央工作台的三视图切换器（#216 S1）。
 *
 * 唯一职责：把「当前视图」渲染成一组标签，并在点击时回调。视图的顺序、编号、
 * 文案与快捷键数字**不在这里定义**（`lib/study-thread/workbench-view.ts` 是唯一所有者）。
 * 「导图」在现有视图旁打开项目导图。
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
import { useSlidingIndicator } from '@/lib/use-sliding-indicator'

export function WorkbenchViewBar({
  active,
  onSelect,
  onOpenMap,
  statuses,
}: {
  active: WorkbenchViewId
  onSelect: (view: WorkbenchViewId) => void
  onOpenMap: () => void
  /**
   * 每个视图的内容状态词（「已就绪」「未写」…）。相位与文案的唯一所有者仍是
   * `lib/study-thread/pane-content-state.ts`；这里只负责显示，没有内容状态时
   * 不造一个「就绪」出来。
   */
  statuses?: Partial<Record<WorkbenchViewId, { text: string; phase: string; showInCompact?: boolean }>>
}) {
  const { containerRef, indicatorRef, ready, indicatorStyle } = useSlidingIndicator({
    activeKey: active,
  })

  return (
    <div
      ref={(node) => {
        containerRef.current = node
      }}
      className="relative flex min-w-0 max-w-full items-center gap-1 overflow-x-auto rounded-control bg-[var(--surface-soft)] p-1"
      role="tablist"
      aria-label="学习视图切换"
    >
      {ready ? (
        <span
          ref={indicatorRef}
          aria-hidden="true"
          data-motion-indicator="workbench-view"
          className="pointer-events-none absolute rounded-control bg-[var(--panel-bg)]"
          style={indicatorStyle}
        />
      ) : null}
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
            data-motion-active={selected ? 'true' : undefined}
            aria-keyshortcuts={`Control+${viewShortcutKey(spec)} Meta+${viewShortcutKey(spec)}`}
            aria-describedby={status ? `workbench-view-status-${spec.id}` : undefined}
            title={`${viewTitle(spec)}（${shortcut}）${status ? ` · ${status.text}` : ''}`}
            data-testid={`workbench-view-${spec.id}`}
            onClick={() => onSelect(spec.id)}
            className={`relative z-10 min-h-8 shrink-0 whitespace-nowrap rounded-control px-2 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-[var(--ring)] @[720px]:px-3 ${
              selected
                ? `${ready ? 'bg-transparent' : 'bg-[var(--panel-bg)]'} font-medium text-[var(--ink)]`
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
                className={`ml-1 whitespace-nowrap text-[var(--muted)] ${status.showInCompact ? 'inline' : 'hidden @[920px]:inline'}`}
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
        aria-haspopup="dialog"
        onClick={onOpenMap}
        data-testid="workbench-view-map"
        className="h-8 min-h-8 shrink-0 gap-1 whitespace-nowrap px-2 text-xs @[720px]:px-3"
      >
        <Icon icon={GitBranch} className="h-4 w-4" />
        导图
      </Button>
    </div>
  )
}
