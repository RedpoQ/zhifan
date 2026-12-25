import type { LearningUnitResponse } from '@/lib/api-types'

// Bound the number of interactive SVG nodes and Tab stops per page.
export const MAP_NODE_LIMIT = 32
const UNIT_WIDTH = 256
const LINE_HEIGHT = 20

export type MapNode = {
  id: string
  unit: LearningUnitResponse
  label: string
  lines: string[]
  x: number
  y: number
  width: number
  height: number
}

export type MapBranch = { parent: MapNode }
export type MapPage = { branches: MapBranch[]; width: number; height: number }

function node(unit: LearningUnitResponse, label: string, y: number): MapNode {
  const characters = Array.from(label)
  const lineLength = Math.floor((UNIT_WIDTH - 32) / 16)
  const lines: string[] = []
  for (let start = 0; start < characters.length; start += lineLength) {
    lines.push(characters.slice(start, start + lineLength).join(''))
  }
  return {
    id: unit.id,
    unit,
    label,
    lines,
    x: 0,
    y,
    width: UNIT_WIDTH,
    height: lines.length * LINE_HEIGHT + 40,
  }
}

/** One page holds at most `MAP_NODE_LIMIT` material-unit nodes; every unit is one node. */
export function layoutKnowledgeMap(units: readonly LearningUnitResponse[]): MapPage[] {
  const pages: MapPage[] = []
  let page: MapPage | null = null
  for (const unit of units) {
    if (!page || page.branches.length >= MAP_NODE_LIMIT) {
      page = { branches: [], width: UNIT_WIDTH, height: 0 }
      pages.push(page)
    }
    const parent = node(unit, unit.title.trim() || '未命名单元', page.height)
    page.branches.push({ parent })
    page.height += parent.height + 20
  }
  return pages
}
