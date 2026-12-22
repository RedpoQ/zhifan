export const CONCEPT_MAP_WIDTH = 960
export const CONCEPT_MAP_HEIGHT = 560

export type ConceptNodePosition = {
  x: number
  y: number
}

function angleOf(index: number, count: number): number {
  if (count === 1) return 0
  if (count === 2) return index * Math.PI
  return -Math.PI / 2 + (index * 2 * Math.PI) / count
}

/**
 * One ring over `ring`, centred on the canvas (or on the focused node). Places
 * one concept in the middle, or splits two of them left and right.
 */
function placeRing(
  ring: readonly { id: string }[],
  centerX: number,
  centerY: number,
): Map<string, ConceptNodePosition> {
  const positions = new Map<string, ConceptNodePosition>()
  const radiusX = ring.length > 2 ? 340 : 260
  const radiusY = ring.length > 2 ? 200 : 0
  ring.forEach((concept, index) => {
    const angle = angleOf(index, ring.length)
    positions.set(concept.id, {
      x: centerX + Math.cos(angle) * radiusX,
      y: centerY + Math.sin(angle) * radiusY,
    })
  })
  return positions
}

/**
 * Radial layout over the visible concepts. A focused concept sits in the centre
 * and its 1-hop neighbours ring around it, so opening a node recentres the view.
 */
export function layoutConceptMap(
  concepts: readonly { id: string }[],
  focusId?: string | null,
): Map<string, ConceptNodePosition> {
  if (concepts.length === 0) return new Map()
  const centerX = CONCEPT_MAP_WIDTH / 2
  const centerY = CONCEPT_MAP_HEIGHT / 2
  const focus = focusId ? concepts.find((concept) => concept.id === focusId) : undefined
  if (!focus) {
    if (concepts.length === 1) {
      return new Map([[concepts[0].id, { x: centerX, y: centerY }]])
    }
    return placeRing(concepts, centerX, centerY)
  }
  const positions = new Map([[focus.id, { x: centerX, y: centerY }]])
  const neighbours = concepts.filter((concept) => concept.id !== focusId)
  for (const [id, position] of placeRing(neighbours, centerX, centerY)) {
    positions.set(id, position)
  }
  return positions
}
