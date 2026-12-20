/**
 * 递归渲染 split tree。
 *
 * - 叶子渲染一个 {@link PaneView}；
 * - 分屏节点渲染两段 + 分隔条；分隔条支持键盘（可测、无需鼠标）与指针拖动，
 *   比例写回 store（`setRatio` 内部 clamp 到 [0.1, 0.9]）。
 */

import { PaneView } from './PaneView'
import type { ViewRegistry } from './registry'
import { SeparatorHandle } from '@/components/ui/separator-handle'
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
  /** 标签条已上移到顶栏时，逐层传给叶子分区（见 `PaneViewProps.hoistTabs`）。 */
  hoistTabs?: boolean
}

export function SplitContainer({
  node,
  store,
  registry,
  focusedPaneId,
  adapterIndex,
  hoistTabs = false,
}: SplitContainerProps) {
  if (node.kind === 'pane') {
    return (
      <PaneView
        paneId={node.paneId}
        store={store}
        registry={registry}
        focused={node.paneId === focusedPaneId}
        adapterIndex={adapterIndex}
        hoistTabs={hoistTabs}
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
          ? 'flex min-h-0 min-w-0 flex-1 flex-col gap-2 p-2 md:flex-row'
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
          hoistTabs={hoistTabs}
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
          hoistTabs={hoistTabs}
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
 * 内容分屏之间的分隔条。交互与可访问语义来自 `components/ui/SeparatorHandle`
 * （与外壳的 `PaneResizer` 共用一份实现），这里只提供**内容分屏这一侧的刻度**：
 *
 * - 比例归 `workspaceStore` 的某个 split 节点，纯内容状态；两端都钳到
 *   [0.1, 0.9]，两段都不能消失，所以没有「折叠」这个状态；
 * - `Home` 缩到最小、`End` 放到最大、`Enter`/双击回中线、方向键步长 0.05；
 * - 拖动跨度在按下时量父容器（分屏容器）的 `clientWidth` / `clientHeight`，
 *   起点比例就是当前比例。
 *
 * 这些语义与外壳分隔线**故意不同**（外壳是 `Home` 回默认 + `End` 折叠栏位，
 * 步长 0.01，比例存 localStorage）。重构后差异全部落在 prop 上，不再各写一遍
 * 指针/键盘/命中层实现：
 *
 * | 手势 | 外壳 `PaneResizer` | 内容 `SplitHandle` |
 * | --- | --- | --- |
 * | 拖动 | 比例增量，夹到 px 区间换算的 min/max | 比例增量，夹到 [0.1, 0.9] |
 * | 双击 | 恢复默认比例 | 回到 50% |
 * | `Home` | 恢复默认比例 | 缩到最小比例 |
 * | `End` | 折叠/展开栏位 | 放到最大比例 |
 * | `Enter`/Space | 无 | 回到 50% |
 * | 方向键步长 | 0.01 | 0.05 |
 * | 拖到最小松手 | 折叠栏位 | 无（只是停在最小比例） |
 */
function SplitHandle({ axis, ratio, splitId, store }: SplitHandleProps) {
  const horizontal = axis === 'horizontal'

  return (
    <SeparatorHandle
      label="调整分区大小"
      orientation={horizontal ? 'vertical' : 'horizontal'}
      ratio={ratio}
      min={MIN_SPLIT_RATIO}
      max={MAX_SPLIT_RATIO}
      step={KEYBOARD_STEP}
      // 跨度在按下时量：分屏容器是分隔条的父元素，它的宽/高才是这条比例覆盖的范围。
      resolveDragGeometry={(element) => {
        const container = element.parentElement
        if (!container) return null
        const extent = horizontal ? container.clientWidth : container.clientHeight
        return extent ? { extent, startRatio: ratio } : null
      }}
      onChange={(next) => store.setRatio(splitId, next)}
      onDoubleClick={() => store.setRatio(splitId, 0.5)}
      onHome={() => store.setRatio(splitId, MIN_SPLIT_RATIO)}
      onEnd={() => store.setRatio(splitId, MAX_SPLIT_RATIO)}
      onEnter={() => store.setRatio(splitId, 0.5)}
      visualWidth={SPLIT_HANDLE_VISUAL_WIDTH}
      description="方向键微调，Home 缩到最小，End 放到最大，Enter 或双击回到中线"
      testId={`workspace-split-handle-${splitId}`}
      hitTestId={`workspace-split-hit-${splitId}`}
      className={
        horizontal
          ? 'w-2 rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
          : 'h-2 rounded-full bg-[var(--border)] hover:bg-[var(--primary)]/40'
      }
    />
  )
}
