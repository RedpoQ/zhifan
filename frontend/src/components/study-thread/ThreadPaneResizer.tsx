import { useRef, type KeyboardEvent, type PointerEvent as ReactPointerEvent } from 'react'

import type { StudyThreadPaneId } from '@/lib/study-thread/pane-content-state'

/** 三个 pane 的标识只有一份定义（`pane-content-state.ts`），这里只做命名别名。 */
export type ThreadPaneId = StudyThreadPaneId

interface ThreadPaneResizerProps {
  leftPane: ThreadPaneId
  rightPane: ThreadPaneId
  onPreview: (left: ThreadPaneId, right: ThreadPaneId, deltaPx: number) => void
  onCommit: () => void
  onStep: (left: ThreadPaneId, right: ThreadPaneId, direction: -1 | 1) => void
  onReset: () => void
}

/**
 * 7px 垂直分隔手柄（V4 PaneResizer 规格）：
 * 拖动期间直接由调用方改 DOM flexGrow（零 React 重渲染），松手落盘。
 * 支持双击 / Home 复位，ArrowLeft / ArrowRight 键盘步进。
 */
export function ThreadPaneResizer({
  leftPane,
  rightPane,
  onPreview,
  onCommit,
  onStep,
  onReset,
}: ThreadPaneResizerProps) {
  const dragStartX = useRef<number | null>(null)

  function handlePointerDown(event: ReactPointerEvent<HTMLDivElement>) {
    if (event.button !== 0) return
    event.preventDefault()
    dragStartX.current = event.clientX
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }

  function handlePointerMove(event: ReactPointerEvent<HTMLDivElement>) {
    if (dragStartX.current === null) return
    const delta = event.clientX - dragStartX.current
    dragStartX.current = event.clientX
    onPreview(leftPane, rightPane, delta)
  }

  function handlePointerUp(event: ReactPointerEvent<HTMLDivElement>) {
    if (dragStartX.current === null) return
    dragStartX.current = null
    event.currentTarget.releasePointerCapture?.(event.pointerId)
    onCommit()
  }

  function handleKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === 'ArrowLeft') {
      event.preventDefault()
      onStep(leftPane, rightPane, -1)
    } else if (event.key === 'ArrowRight') {
      event.preventDefault()
      onStep(leftPane, rightPane, 1)
    } else if (event.key === 'Home') {
      event.preventDefault()
      onReset()
    }
  }

  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label="调整分栏宽度"
      tabIndex={0}
      data-testid={`thread-resizer-${leftPane}-${rightPane}`}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onPointerCancel={handlePointerUp}
      onDoubleClick={onReset}
      onKeyDown={handleKeyDown}
      className="group relative hidden w-[7px] shrink-0 cursor-col-resize select-none items-center justify-center bg-transparent transition-colors hover:bg-[var(--state-hover)] focus-visible:bg-[var(--state-hover)] focus-visible:outline-none lg:flex"
    >
      <span
        aria-hidden="true"
        className="h-full w-px bg-[var(--border)] transition-colors group-hover:w-[2px] group-hover:bg-[var(--primary)] group-focus-visible:w-[2px] group-focus-visible:bg-[var(--primary)]"
      />
    </div>
  )
}
