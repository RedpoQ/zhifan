export const CONCEPT_MAP_WIDTH = 960
export const CONCEPT_MAP_HEIGHT = 560

export type ConceptNodePosition = {
  x: number
  y: number
}

export function layoutConceptMap(
  concepts: readonly { id: string }[],
): Map<string, ConceptNodePosition> {
  const positions = new Map<string, ConceptNodePosition>()
  if (concepts.length === 0) return positions
  const centerX = CONCEPT_MAP_WIDTH / 2
  const centerY = CONCEPT_MAP_HEIGHT / 2
  if (concepts.length === 1) {
    positions.set(concepts[0].id, { x: centerX, y: centerY })
    return positions
  }
  const radiusX = concepts.length === 2 ? 260 : 340
  const radiusY = concepts.length === 2 ? 0 : 200
  concepts.forEach((concept, index) => {
    const angle = -Math.PI / 2 + (index * 2 * Math.PI) / concepts.length
    positions.set(concept.id, {
      x: centerX + Math.cos(angle) * radiusX,
      y: centerY + Math.sin(angle) * radiusY,
    })
  })
  return positions
}
