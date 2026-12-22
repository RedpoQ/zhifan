import type {
  ConceptCandidate,
  ConceptOverlay,
  ConceptRelationCandidate,
} from '@/lib/clients/study-threads'

/**
 * Upper bound of a 1-hop view (#1191): 8–12 nodes, and the focus node counts
 * towards it. Expanding raises the budget by one limit instead of drawing the
 * whole graph again.
 */
export const FOCUS_NODE_LIMIT = 12

/** Backend source types that are not learner-visible evidence by themselves. */
const MODEL_INFERENCE_SOURCE = 'model_inference'

export type ConceptMapFilters = {
  onlyDifficulty: boolean
  onlyConfirmedSource: boolean
}

export type ConceptMapSubgraph = {
  concepts: ConceptCandidate[]
  relations: ConceptRelationCandidate[]
}

export type FocusView = ConceptMapSubgraph & {
  focusId: string
  neighbourTotal: number
  hiddenNeighbourCount: number
}

/**
 * "Confirmed source" means at least one source item that is not a model
 * inference, so a candidate with no source at all stays out of that filter.
 */
export function hasConfirmedSource(concept: ConceptCandidate): boolean {
  return concept.sources.some((source) => source.sourceType !== MODEL_INFERENCE_SOURCE)
}

export function isDifficultyConcept(
  concept: ConceptCandidate,
  overlayByConcept: ReadonlyMap<string, ConceptOverlay>,
): boolean {
  return overlayByConcept.get(concept.id)?.state === 'difficulty'
}

export function filterConceptMap({
  concepts,
  relations,
  filters,
  overlayByConcept,
}: {
  concepts: readonly ConceptCandidate[]
  relations: readonly ConceptRelationCandidate[]
  filters: ConceptMapFilters
  overlayByConcept: ReadonlyMap<string, ConceptOverlay>
}): ConceptMapSubgraph {
  const visible = concepts.filter((concept) => {
    if (filters.onlyDifficulty && !isDifficultyConcept(concept, overlayByConcept)) {
      return false
    }
    if (filters.onlyConfirmedSource && !hasConfirmedSource(concept)) return false
    return true
  })
  const ids = new Set(visible.map((concept) => concept.id))
  return {
    concepts: visible,
    relations: relations.filter(
      (relation) => ids.has(relation.fromConceptId) && ids.has(relation.toConceptId),
    ),
  }
}

/**
 * Focus node plus its direct neighbours, with only the edges touching the focus
 * node. The focus node always comes first so the layout can centre on it.
 */
export function focusViewOf({
  focusId,
  concepts,
  relations,
  nodeLimit = FOCUS_NODE_LIMIT,
}: {
  focusId: string
  concepts: readonly ConceptCandidate[]
  relations: readonly ConceptRelationCandidate[]
  nodeLimit?: number
}): FocusView | null {
  const focus = concepts.find((concept) => concept.id === focusId)
  if (!focus) return null

  const neighbourIds: string[] = []
  for (const relation of relations) {
    const other =
      relation.fromConceptId === focusId
        ? relation.toConceptId
        : relation.toConceptId === focusId
          ? relation.fromConceptId
          : null
    if (!other || other === focusId || neighbourIds.includes(other)) continue
    neighbourIds.push(other)
  }

  const budget = Math.max(1, nodeLimit)
  const shownIds = neighbourIds.slice(0, budget - 1)
  const shown = new Set(shownIds)
  const byId = new Map(concepts.map((concept) => [concept.id, concept]))
  const visibleIds = new Set([focusId, ...shownIds])
  return {
    focusId,
    concepts: [
      focus,
      ...shownIds.flatMap((id) => {
        const neighbour = byId.get(id)
        return neighbour ? [neighbour] : []
      }),
    ],
    relations: relations.filter(
      (relation) =>
        visibleIds.has(relation.fromConceptId) &&
        visibleIds.has(relation.toConceptId) &&
        (relation.fromConceptId === focusId || relation.toConceptId === focusId),
    ),
    neighbourTotal: neighbourIds.length,
    hiddenNeighbourCount: neighbourIds.filter((id) => !shown.has(id)).length,
  }
}
