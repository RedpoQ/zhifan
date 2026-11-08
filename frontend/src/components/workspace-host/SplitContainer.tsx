/**
 * 递归渲染 split tree。
 *
 * - 叶子渲染一个 {@link PaneView}；
 * - 分屏节点渲染两段 + 分隔条；分隔条支持键盘（可测、无需鼠标）与指针拖动，
 *   比例写回 store（`setRatio` 内部 clamp 到 [0.1, 0.9]）。
 */

import { useRef, type KeyboardEvent, type PointerEvent } from 'react'

import { PaneView } from './PaneView'
import type { ViewRegistry } from './registry'
import { MAX_SPLIT_RATIO, MIN_SPLIT_RATIO, type LayoutNode, type SplitAxis } from '@/lib/workspace/layout'
import type { WorkspaceStore } from '@/lib/workspace/workspace-store'
import type { AdapterIndex } from '@/lib/workspace/view-adapter'

const KEYBOARD_STEP = 0.05

export interface SplitContainerProps {
  node: LayoutNode
  store: WorkspaceStore
  registry: ViewRegistry
  focusedPaneId: string
  adapterIndex: AdapterIndex
}

export function SplitContainer({
  node,
  store,
  registry,
  focusedPaneId,
  adapterIndex,
}: SplitContainerProps) {
  if (node.kind === 'pane') {
    return (
      <PaneView
        paneId={node.paneId}
        store={store}
        registry={registry}
        focused={node.paneId === focusedPaneId}
        adapterIndex={adapterIndex}
      />
    )
  }

  const horizontal = node.axis === 'horizontal'
  return (
    <div
      data-testid={`workspace-split-${node.splitId}`}
      data-axis={node.axis}
      className={
        horizontal
          ? 'flex min-h-0 min-w-0 flex-1 flex-row gap-2 p-2'
          : 'flex min-h-0 min-w-0 flex-1 flex-col gap-2 p-2'
      }
    >
      <div className="flex min-h-0 min-w-0" style={{ flexGrow: node.ratio, flexBasis: 0 }}>
        <SplitContainer
          node={node.first}
          store={store}
          registry={registry}
          focusedPaneId={focusedPaneId}
          adapterIndex={adapterIndex}
        />
      </div>
      <SplitHandle axis={node.axis} ratio={node.ratio} splitId={node.splitId} store={store} />
      <div className="flex min-h-0 min-w-0" style={{ flexGrow: 1 - node.ratio, flexBasis: 0 }}>
        <SplitContainer
          node={node.second}
          store={store}
          registry={registry}
          focusedPaneId={focusedPaneId}
          adapterIndex={adapterIndex}
        />
      </div>
    </div>
  )
}

interface SplitHandleProps {
  axis: SplitAxis
  ratio: number
  splitId: string
  store: WorkspaceStore
}

function SplitHandle({ axis, ratio, splitId, store }: SplitHandleProps) {
  const handleRef = useRef<HTMLDivElement | null>(null)
  const dragRef = useRef<{ start: number; size: number; ratio: number } | null>(null)
  const horizontal = axis === 'horizontal'

  function onKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    const decreaseKey = horizontal ? 'ArrowLeft' : 'ArrowUp'
    const increaseKey = horizontal ? 'ArrowRight' : 'ArrowDown'

    if (event.key === decreaseKey) {
      event.preventDefault()
      store.setRatio(splitId, ratio - KEYBOARD_STEP)
      return
    }
    if (event.key === increaseKey) {
      event.preventDefault()
      store.setRatio(splitId, ratio + KEYBOARD_STEP)
      return
    }
    if (event.key === 'Home') {
      event.preventDefault()
      store.setRatio(splitId, MIN_SPLIT_RATIO)
      return
    }
    if (event.key === 'End') {
      event.preventDefault()
      store.setRatio(splitId, MAX_SPLIT_RATIO)
      return
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault()
      store.setRatio(splitId, 0.5)
    }
  }

  function onPointerDown(event: PointerEvent<HTMLDivElement>) {
    const container = handleRef.current?.parentElement
    if (!container) return
    const size = horizontal ? container.clientWidth : container.clientHeight
    if (!size) return
    dragRef.current = {
      start: horizontal ? event.clientX : event.clientY,
      size,
      ratio,
    }
    event.currentTarget.setPointerCapture?.(event.pointerId)
  }

  function onPointerMove(event: PointerEvent<HTMLDivElement>) {
    const drag = dragRef.current
    if (!drag) return
    const current = horizontal ? event.clientX : event.clientY
    store.setRatio(splitId, drag.ratio + (current - drag.start) / drag.size)
  }

  function endDrag(event: PointerEvent<HTMLDivElement>) {
    if (!dragRef.current) return
    dragRef.current = null
    event.currentTarget.releasePointerCapture?.(event.pointerId)
  }

  return (
    <div
      ref={handleRef}
      role="separator"
      aria-orientation={horizontal ? 'vertical' : 'horizontal'}
      aria-label="调整分区大小"
      aria-valuenow={Math.round(ratio * 100)}
      aria-valuemin={Math.round(MIN_SPLIT_RATIO * 100)}
      aria-valuemax={Math.round(MAX_SPLIT_RATIO * 100)}
      tabIndex={0}
      data-testid={`workspace-split-handle-${splitId}`}
      onKeyDown={onKeyDown}
      onDoubleClick={() => store.setRatio(splitId, 0.5)}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      className={
        horizontal
          ? 'w-2 shrink-0 cursor-col-resize rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
          : 'h-2 shrink-0 cursor-row-resize rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
      }
    />
  )
}
