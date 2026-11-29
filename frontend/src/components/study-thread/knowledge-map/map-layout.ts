import type { LearningUnitResponse } from '@/lib/api-types'

// Bound the number of interactive SVG nodes and Tab stops per page, including parents.
export const MAP_NODE_LIMIT = 32
const UNIT_WIDTH = 256
const DETAIL_WIDTH = 320
const DETAIL_X = UNIT_WIDTH + 64
const LINE_HEIGHT = 20

export type MapNode = {
  id: string
  unit: LearningUnitResponse
  label: string
  kind: 'unit' | 'concept' | 'difficulty'
  lines: string[]
  x: number
  y: number
  width: number
  height: number
}

export type MapBranch = { parent: MapNode; children: MapNode[] }
export type MapPage = { branches: MapBranch[]; width: number; height: number }

function node(
  unit: LearningUnitResponse,
  kind: MapNode['kind'],
  label: string,
  index: number,
  y: number,
): MapNode {
  const width = kind === 'unit' ? UNIT_WIDTH : DETAIL_WIDTH
  const characters = Array.from(label)
  const lineLength = Math.floor((width - 32) / 16)
  const lines = []
  for (let start = 0; start < characters.length; start += lineLength) {
    lines.push(characters.slice(start, start + lineLength).join(''))
  }
  return {
    id: JSON.stringify([unit.id, kind, index]), unit, label, kind, lines,
    x: kind === 'unit' ? 0 : DETAIL_X, y, width,
    height: lines.length * LINE_HEIGHT + (kind === 'unit' ? 40 : 16),
  }
}

export function layoutKnowledgeMap(units: readonly LearningUnitResponse[]): MapPage[] {
  const pages: MapPage[] = []
  let page: MapPage = { branches: [], width: UNIT_WIDTH, height: 0 }
  let remaining = MAP_NODE_LIMIT

  function finishPage() {
    pages.push(page)
    page = { branches: [], width: UNIT_WIDTH, height: 0 }
    remaining = MAP_NODE_LIMIT
  }

  for (const unit of units) {
    const details = [
      ...unit.keyPoints.map((text) => ({ kind: 'concept' as const, label: text.trim() })),
      ...unit.difficulties.map((text) => ({ kind: 'difficulty' as const, label: text.trim() })),
    ].filter(({ label }) => label)
    const title = unit.title.trim() || '未命名单元'

    for (let offset = 0; ; offset += MAP_NODE_LIMIT - 1) {
      const segment = details.slice(offset, offset + MAP_NODE_LIMIT - 1)
      const count = segment.length + 1
      if (count > remaining) finishPage()

      let y = page.height
      const children = segment.map(({ kind, label }, index) => {
        const child = node(unit, kind, kind === 'difficulty' ? '难点 · ' + label : label, offset + index, y)
        y += child.height + 8
        return child
      })
      const parent = node(unit, 'unit', title, offset, page.height)
      const height = Math.max(parent.height, y - page.height - 8)
      parent.y += (height - parent.height) / 2
      page.branches.push({ parent, children })
      if (children.length) page.width = DETAIL_X + DETAIL_WIDTH
      page.height += height + 20
      remaining -= count
      if (offset + segment.length >= details.length) break
    }
  }
  if (page.branches.length) finishPage()
  return pages
}
