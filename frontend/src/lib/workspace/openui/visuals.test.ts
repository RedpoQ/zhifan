import { describe, expect, it } from 'vitest'

import { activeTraceStep, layoutDiagram, plotGeometry, type DiagramEdgeInput } from './visuals'

const NODES = [
  { id: 'a', label: '输入' },
  { id: 'b', label: '判断' },
  { id: 'c', label: '缩小区间' },
  { id: 'd', label: '返回' },
]
const EDGES: DiagramEdgeInput[] = [
  { from: 'a', to: 'b', label: '读取' },
  { from: 'b', to: 'c' },
  { from: 'c', to: 'b' },
  { from: 'b', to: 'd' },
]

describe('结构图布局', () => {
  it('同一输入得到同一组坐标（确定性）', () => {
    const first = layoutDiagram(NODES, EDGES)
    const second = layoutDiagram(NODES, EDGES)
    expect(second).toEqual(first)
  })

  it('按依赖分层：上游节点在上，同层不重叠', () => {
    const layout = layoutDiagram(NODES, EDGES)
    const byId = new Map(layout.boxes.map((box) => [box.id, box]))
    expect(byId.get('a')!.y).toBeLessThan(byId.get('b')!.y)
    expect(byId.get('b')!.y).toBeLessThan(byId.get('d')!.y)

    const sameRow = layout.boxes.filter((box) => box.y === byId.get('c')!.y)
    for (const left of sameRow) {
      for (const right of sameRow) {
        if (left.id === right.id) continue
        const overlap = left.x < right.x + right.width && right.x < left.x + left.width
        expect(overlap).toBe(false)
      }
    }
  })

  it('有环也不会无限循环，每条边都有路径与标签锚点', () => {
    const layout = layoutDiagram(NODES, EDGES)
    expect(layout.edges).toHaveLength(EDGES.length)
    for (const edge of layout.edges) {
      expect(edge.path.startsWith('M ')).toBe(true)
      expect(Number.isFinite(edge.labelAt.x)).toBe(true)
      expect(Number.isFinite(edge.labelAt.y)).toBe(true)
    }
  })

  it('引用不存在节点的边被跳过，不产生悬空路径', () => {
    const layout = layoutDiagram(NODES, [{ from: 'a', to: 'ghost' }])
    expect(layout.edges).toEqual([])
    expect(layout.boxes).toHaveLength(NODES.length)
  })

  it('高度随层数增长，宽度固定', () => {
    const flat = layoutDiagram([{ id: 'a', label: 'A' }], [])
    const tall = layoutDiagram(NODES, [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }, { from: 'c', to: 'd' }])
    expect(flat.width).toBe(tall.width)
    expect(tall.height).toBeGreaterThan(flat.height)
  })
})

describe('曲线几何', () => {
  const range = { xMin: 0, xMax: 10, yMin: 0, yMax: 100 }

  it('点按 x 升序连接，坐标落在 viewBox 内', () => {
    const geometry = plotGeometry({
      ...range,
      points: [
        { x: 8, y: 80 },
        { x: 2, y: 20 },
        { x: 5, y: 50 },
      ],
    })

    expect(geometry.marks).toHaveLength(3)
    expect(geometry.path?.startsWith('M ')).toBe(true)
    for (const mark of geometry.marks) {
      expect(mark.x).toBeGreaterThanOrEqual(0)
      expect(mark.x).toBeLessThanOrEqual(geometry.width)
      expect(mark.y).toBeGreaterThanOrEqual(0)
      expect(mark.y).toBeLessThanOrEqual(geometry.height)
    }
    expect(geometry.marks[0].x).toBeLessThan(geometry.marks[1].x)
  })

  it('联动值被夹到横轴范围内，越界不会画到图外', () => {
    const inside = plotGeometry({ ...range, points: [{ x: 1, y: 1 }], markerValue: 5 })
    const below = plotGeometry({ ...range, points: [{ x: 1, y: 1 }], markerValue: -50 })
    const above = plotGeometry({ ...range, points: [{ x: 1, y: 1 }], markerValue: 999 })

    expect(inside.markerX).not.toBeNull()
    expect(below.markerX).toBeLessThan(inside.markerX!)
    expect(above.markerX).toBeGreaterThan(inside.markerX!)
    const left = plotGeometry({ ...range, points: [{ x: 0, y: 0 }], markerValue: 0 })
    const right = plotGeometry({ ...range, points: [{ x: 0, y: 0 }], markerValue: 10 })
    expect(below.markerX).toBe(left.markerX)
    expect(above.markerX).toBe(right.markerX)
  })

  it('没有联动值时没有标记', () => {
    const geometry = plotGeometry({ ...range, points: [{ x: 1, y: 1 }] })
    expect(geometry.markerX).toBeNull()
  })

  it('单点没有折线，但保留标记', () => {
    const geometry = plotGeometry({ ...range, points: [{ x: 3, y: 30 }] })
    expect(geometry.path).toBeNull()
    expect(geometry.marks).toHaveLength(1)
  })
})

describe('代码轨迹联动', () => {
  it('四舍五入并夹到有效步骤', () => {
    expect(activeTraceStep(0, 4)).toBe(0)
    expect(activeTraceStep(2.4, 4)).toBe(2)
    expect(activeTraceStep(2.6, 4)).toBe(3)
    expect(activeTraceStep(-9, 4)).toBe(0)
    expect(activeTraceStep(99, 4)).toBe(3)
    expect(activeTraceStep(Number.NaN, 4)).toBeNull()
    expect(activeTraceStep(1, 0)).toBeNull()
  })
})
