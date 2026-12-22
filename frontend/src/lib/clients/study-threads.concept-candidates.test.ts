import { beforeEach, describe, expect, it, vi } from 'vitest'

import { type Transport } from '@/lib/transport'

import {
  getConceptCandidates,
  getConceptMapOverlays,
  getLearningWorkspaceProjection,
  previewConceptCandidates,
  type ConceptCandidateProjection,
  type ConceptMapOverlays,
} from './study-threads'

const sendMock = vi.fn<Transport['send']>()

vi.mock('@/lib/transport', () => ({
  getTransport: () => ({ send: sendMock }),
}))

const PROJECTION: ConceptCandidateProjection = {
  projectionVersion: 'concept_candidate_projection_v1',
  workspace: { id: 't-1', revision: 2 },
  stamp: 'sha256:abc',
  readOnly: true,
  writesFormalFacts: false,
  limitations: [],
  concepts: [
    {
      id: 'concept-1',
      label: '图 3',
      description: null,
      status: 'unconfirmed',
      confirmed: false,
      uncertainty: { state: 'unconfirmed', basis: 'candidate_only' },
      origin: 'derived',
      proposedBy: [],
      sources: [
        {
          sourceType: 'learning_unit',
          revision: 'rev-1',
          locator: { documentId: 'doc-1', learningUnitId: 'unit-1' },
        },
      ],
    },
  ],
  relations: [],
}

describe('study-threads concept candidates client (#1158)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('reads the read-only candidate projection from the concept-candidates endpoint', async () => {
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(PROJECTION),
    })

    const projection = await getConceptCandidates('t/1')

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: '/api/study-threads/t%2F1/concept-candidates',
      }),
    )
    expect(projection).toEqual(PROJECTION)
  })

  it('sends proposed candidates to the preview endpoint and returns the read-only projection', async () => {
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(PROJECTION),
    })

    const input = {
      proposedConcepts: [{ label: '模型概念', proposedBy: 'learner' }],
      proposedRelations: [
        {
          fromLabel: '模型概念',
          toLabel: '图 3',
          relationType: 'prerequisite_for',
          expression: '先理解模型概念',
          proposedBy: 'learner',
        },
      ],
    }
    const projection = await previewConceptCandidates('t-1', input)

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'POST',
        path: '/api/study-threads/t-1/concept-candidates/preview',
        json: input,
      }),
    )
    expect(projection).toEqual(PROJECTION)
  })

  it('maps preview failures through the shared study-thread error shape', async () => {
    sendMock.mockResolvedValue({
      status: 422,
      contentType: 'application/json',
      text: JSON.stringify({
        detail: {
          code: 'INVALID_CONCEPT_CANDIDATE_INPUT',
          message: '关系引用的 Concept 候选不存在：不存在。',
        },
      }),
    })

    await expect(
      previewConceptCandidates('t-1', {
        proposedConcepts: [{ label: '甲' }],
        proposedRelations: [{ fromLabel: '甲', toLabel: '不存在' }],
      }),
    ).rejects.toMatchObject({
      code: 'INVALID_CONCEPT_CANDIDATE_INPUT',
      status: 422,
      message: '关系引用的 Concept 候选不存在：不存在。',
    })
  })

  it('reads the read-only overlay projection from the concept-map-overlays endpoint', async () => {
    const overlays: ConceptMapOverlays = {
      projectionVersion: 'concept_overlay_projection_v1',
      workspace: { id: 't/1', revision: 2 },
      stamp: 'sha256:overlay',
      readOnly: true,
      writesFormalFacts: false,
      limitations: ['只读'],
      objective: {
        objectiveVersionId: null,
        available: false,
        actionText: null,
        contentText: null,
        criterionAcceptedTexts: [],
        basis: 'workspace_has_no_objective_version',
      },
      concepts: [],
    }
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(overlays),
    })

    const result = await getConceptMapOverlays('t/1')

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: '/api/study-threads/t%2F1/concept-map-overlays',
      }),
    )
    expect(result).toEqual(overlays)
  })

  it('reads the unified workspace projection from the workspace-projection endpoint', async () => {
    const projection = {
      projectionVersion: 'learning_workspace_projection_v1',
      workspace: { id: 't/1', revision: 4 },
      stamp: 'sha256:unified',
    }
    sendMock.mockResolvedValue({
      status: 200,
      contentType: 'application/json',
      text: JSON.stringify(projection),
    })

    const result = await getLearningWorkspaceProjection('t/1')

    expect(sendMock).toHaveBeenCalledWith(
      expect.objectContaining({
        method: 'GET',
        path: '/api/study-threads/t%2F1/workspace-projection',
      }),
    )
    expect(result).toEqual(projection)
  })
})
