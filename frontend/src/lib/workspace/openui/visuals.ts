/**
 * v2 图形组件的**纯几何**计算（不碰 DOM、不发请求、不解析任何字符串表达式）。
 *
 * 为什么单独一层：
 * - 后端不生成也不解析 SVG（见 catalog.ts 的注释）；模型只给结构化数据
 *   （节点/边、点坐标、代码行号），几何在这里由数据算出来，渲染层只负责把
 *   数字放进 JSX 的 `<svg>`；
 * - 布局必须确定、可测试：同一份输入永远得到同一组坐标，否则同一张卡片在两次
 *   渲染里会跳动，也没法为它写断言；
 * - 没有布局库：节点上限 12 个，分层 + 等距排布就够了。
 */

export const DIAGRAM_WIDTH = 360
export const DIAGRAM_NODE_HEIGHT = 30
export const DIAGRAM_MAX_NODE_WIDTH = 104

const DIAGRAM_PADDING = 12
const DIAGRAM_ROW_GAP = 62
const DIAGRAM_MIN_NODE_WIDTH = 48

export type DiagramNodeInput = { id: string; label: string; group?: string }

export type DiagramEdgeInput = { from: string; to: string; label?: string }

export type DiagramBox = {
  id: string
  label: string
  x: number
  y: number
  width: number
  height: number
}

export type DiagramEdgePath = {
  from: string
  to: string
  label?: string
  path: string
  /** 边标签的锚点（曲线中点附近）；没有标签时用不到。 */
  labelAt: { x: number; y: number }
}

export type DiagramLayout = {
  width: number
  height: number
  boxes: DiagramBox[]
  edges: DiagramEdgePath[]
}

/**
 * 分层布局：最长路径分层（有环时按节点数封顶的松弛轮数，绝不无限循环），
 * 同层按输入顺序等距排布；跨层边走竖直三次贝塞尔，同层/回边绕右侧。
 */
export function layoutDiagram(
  nodes: readonly DiagramNodeInput[],
  edges: readonly DiagramEdgeInput[],
): DiagramLayout {
  const known = edges.filter((edge) => edge.from !== edge.to)
  const layerOf = new Map<string, number>(nodes.map((node) => [node.id, 0]))

  for (let round = 0; round < nodes.length; round += 1) {
    let changed = false
    for (const edge of known) {
      const from = layerOf.get(edge.from)
      const to = layerOf.get(edge.to)
      if (from === undefined || to === undefined) continue
      if (to < from + 1) {
        layerOf.set(edge.to, from + 1)
        changed = true
      }
    }
    if (!changed) break
  }

  const rows: DiagramNodeInput[][] = []
  for (const node of nodes) {
    const layer = layerOf.get(node.id) ?? 0
    while (rows.length <= layer) rows.push([])
    rows[layer].push(node)
  }

  const rowCount = Math.max(rows.length, 1)
  const slotCount = Math.max(...rows.map((row) => row.length), 1)
  const innerWidth = DIAGRAM_WIDTH - DIAGRAM_PADDING * 2
  const boxWidth = Math.max(
    DIAGRAM_MIN_NODE_WIDTH,
    Math.min(DIAGRAM_MAX_NODE_WIDTH, Math.floor(innerWidth / slotCount) - 8),
  )
  const slotWidth = innerWidth / slotCount

  const boxes: DiagramBox[] = []
  rows.forEach((row, rowIndex) => {
    row.forEach((node, columnIndex) => {
      boxes.push({
        id: node.id,
        label: node.label,
        x: round(DIAGRAM_PADDING + slotWidth * (columnIndex + 0.5) - boxWidth / 2),
        y: round(DIAGRAM_PADDING + rowIndex * DIAGRAM_ROW_GAP),
        width: boxWidth,
        height: DIAGRAM_NODE_HEIGHT,
      })
    })
  })

  const byId = new Map(boxes.map((box) => [box.id, box]))
  const paths: DiagramEdgePath[] = []
  for (const edge of edges) {
    const from = byId.get(edge.from)
    const to = byId.get(edge.to)
    if (!from || !to) continue
    paths.push({
      from: edge.from,
      to: edge.to,
      ...(edge.label ? { label: edge.label } : {}),
      path: edgePath(from, to),
      labelAt: edgeMidpoint(from, to),
    })
  }

  return {
    width: DIAGRAM_WIDTH,
    height: DIAGRAM_PADDING * 2 + DIAGRAM_NODE_HEIGHT + Math.max(rowCount - 1, 0) * DIAGRAM_ROW_GAP,
    boxes,
    edges: paths,
  }
}

function edgeMidpoint(from: DiagramBox, to: DiagramBox): { x: number; y: number } {
  if (to.y > from.y) {
    return {
      x: round((from.x + from.width / 2 + to.x + to.width / 2) / 2),
      y: round((from.y + from.height + to.y) / 2),
    }
  }
  return {
    x: round((from.x + from.width + to.x + to.width) / 2),
    y: round((from.y + from.height / 2 + to.y + to.height / 2) / 2),
  }
}

function edgePath(from: DiagramBox, to: DiagramBox): string {
  if (to.y > from.y) {
    const x1 = round(from.x + from.width / 2)
    const y1 = round(from.y + from.height)
    const x2 = round(to.x + to.width / 2)
    const y2 = round(to.y)
    const bend = round(Math.max((y2 - y1) / 2, 8))
    return `M ${x1} ${y1} C ${x1} ${round(y1 + bend)}, ${x2} ${round(y2 - bend)}, ${x2} ${y2}`
  }
  // 同层或回边：从右侧出、从右侧进，避免压住节点文字。
  const x1 = round(from.x + from.width)
  const y1 = round(from.y + from.height / 2)
  const x2 = round(to.x + to.width)
  const y2 = round(to.y + to.height / 2)
  const offset = Math.min(x1, x2) + 26
  return `M ${x1} ${y1} C ${round(offset)} ${y1}, ${round(offset)} ${y2}, ${x2} ${y2}`
}

export const PLOT_WIDTH = 360
export const PLOT_HEIGHT = 200

const PLOT_PADDING = { left: 36, right: 12, top: 16, bottom: 30 }

export type PlotPointInput = { x: number; y: number }

export type PlotMark = { x: number; y: number }

export type PlotGeometry = {
  width: number
  height: number
  /** 横轴与纵轴两条线，坐标已换算到 viewBox。 */
  axes: { x1: number; y1: number; x2: number; y2: number }[]
  marks: PlotMark[]
  /** 按 x 升序连接的折线；只有一个点时为空。 */
  path: string | null
  /** `bindSliderId` 的联动值在横轴上的位置（已夹到 [xMin, xMax]）。 */
  markerX: number | null
}

export function plotGeometry(input: {
  xMin: number
  xMax: number
  yMin: number
  yMax: number
  points: readonly PlotPointInput[]
  markerValue?: number | null
}): PlotGeometry {
  const { xMin, xMax, yMin, yMax } = input
  const innerWidth = PLOT_WIDTH - PLOT_PADDING.left - PLOT_PADDING.right
  const innerHeight = PLOT_HEIGHT - PLOT_PADDING.top - PLOT_PADDING.bottom
  const spanX = xMax - xMin || 1
  const spanY = yMax - yMin || 1

  const scaleX = (value: number): number =>
    round(PLOT_PADDING.left + ((value - xMin) / spanX) * innerWidth)
  const scaleY = (value: number): number =>
    round(PLOT_PADDING.top + innerHeight - ((value - yMin) / spanY) * innerHeight)

  const marks = [...input.points]
    .sort((left, right) => left.x - right.x)
    .map((point) => ({ x: scaleX(point.x), y: scaleY(point.y) }))

  const markerValue = input.markerValue
  const markerX =
    typeof markerValue === 'number' && Number.isFinite(markerValue)
      ? scaleX(Math.min(Math.max(markerValue, xMin), xMax))
      : null

  return {
    width: PLOT_WIDTH,
    height: PLOT_HEIGHT,
    axes: [
      { x1: PLOT_PADDING.left, y1: PLOT_PADDING.top, x2: PLOT_PADDING.left, y2: PLOT_HEIGHT - PLOT_PADDING.bottom },
      { x1: PLOT_PADDING.left, y1: PLOT_HEIGHT - PLOT_PADDING.bottom, x2: PLOT_WIDTH - PLOT_PADDING.right, y2: PLOT_HEIGHT - PLOT_PADDING.bottom },
    ],
    marks,
    path:
      marks.length > 1
        ? marks.map((mark, index) => `${index === 0 ? 'M' : 'L'} ${mark.x} ${mark.y}`).join(' ')
        : null,
    markerX,
  }
}

/** 代码轨迹的联动值 → 当前步骤下标（0 起）；没有有效步骤时返回 `null`。 */
export function activeTraceStep(value: number, stepCount: number): number | null {
  if (!Number.isFinite(value) || stepCount <= 0) return null
  return Math.min(Math.max(Math.round(value), 0), stepCount - 1)
}

function round(value: number): number {
  return Math.round(value * 10) / 10
}
