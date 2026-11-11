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
import { hitTargetGutter } from '@/lib/chrome/hit-target'
import { MAX_SPLIT_RATIO, MIN_SPLIT_RATIO, type LayoutNode, type SplitAxis } from '@/lib/workspace/layout'
import type { WorkspaceStore } from '@/lib/workspace/workspace-store'
import type { AdapterIndex } from '@/lib/workspace/view-adapter'

const KEYBOARD_STEP = 0.05

/**
 * 内容分隔条的视觉宽度（px）：`w-2` / `h-2`。命中区外扩量由
 * `lib/chrome/hit-target.ts` 的同一份规则算出（≥12px），不在这里另写一个数。
 */
const SPLIT_HANDLE_VISUAL_WIDTH = 8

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

/**
 * 内容分屏之间的分隔条（**与外壳的 `PaneResizer` 不是同一套实现，本批不合并**）。
 *
 * 为什么两套：
 * - 外壳分隔线调的是「左栏/右栏的比例偏好」，塌了就只是图标栏，比例存 localStorage；
 *   它要能被“拖到最小 = 折叠”，而且栏位最小宽度按 px 算（侧栏 48 / 中央 360）。
 * - 内容分隔条调的是 `workspaceStore` 里某个 split 节点的 ratio，纯内容状态；
 *   两端都被钳到 [0.1, 0.9]，任何一都没“折叠”这个状态（pane 不能消失）。
 *
 * 键盘语义因此**故意不同**，两边都把差异写在自己的注释里：
 *
 * | 手势 | 外壳分隔线 `PaneResizer` | 内容分隔条 `SplitHandle` |
 * | --- | --- | --- |
 * | `Home` | 恢复默认比例 | 缩到最小比例 |
 * | `End` | 折叠/展开栏位 | 放到最大比例 |
 * | `Enter`/Space | 无 | 回到 50% |
 * | 双击 | 恢复默认比例 | 回到 50% |
 * | 拖到最小松手 | 折叠栏位 | 无（只是停在最小比例） |
 *
 * 理由：外壳只有两个可折叠对象（侧栏、Agent），`Home` 回默认 + `End` 折叠是那个
 * 场景的操作语法；内容分屏是一次性摆弄，`Home`/`End` 沿用「两端」语义、`Enter`/双击
 * 回中线，用户不会因为这一条分隔条而意外托掉一个面板。
 */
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

  const hitGutter = hitTargetGutter(SPLIT_HANDLE_VISUAL_WIDTH)

  return (
    <div
      ref={handleRef}
      role="separator"
      aria-orientation={horizontal ? 'vertical' : 'horizontal'}
      aria-label="调整分区大小"
      aria-valuenow={Math.round(ratio * 100)}
      aria-valuemin={Math.round(MIN_SPLIT_RATIO * 100)}
      aria-valuemax={Math.round(MAX_SPLIT_RATIO * 100)}
      aria-keyshortcuts="ArrowLeft ArrowRight ArrowUp ArrowDown Home End Enter"
      aria-description="方向键微调，Home 缩到最小，End 放到最大，Enter 或双击回到中线"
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
          ? 'relative w-2 shrink-0 cursor-col-resize rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
          : 'relative h-2 shrink-0 cursor-row-resize rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
      }
    >
      {/*
        命中区外扩：视觉仍是 w-2 / h-2 的 8px 圆角条，透明块把指针目标撑到
        `POINTER_TARGET_MIN`（外扩量来自与外层分隔线同一份规则）。
      */}
      <span
        aria-hidden="true"
        data-testid={`workspace-split-hit-${splitId}`}
        className="absolute"
        style={
          horizontal
            ? { top: 0, bottom: 0, left: -hitGutter, right: -hitGutter }
            : { left: 0, right: 0, top: -hitGutter, bottom: -hitGutter }
        }
      />
    </div>
  )
}
