import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { LearningContextSection } from './AgentLearningContext'
import type { AgentContextState } from '@/lib/agent/session-store'

const SELECTION = {
  documentId: 'doc_1',
  learningUnitId: 'unit_1',
  contentRevisionId: 'rev_a',
  documentTitle: '推理讲义',
  unitTitle: '第三节 相关性',
  blockId: 'block-2',
  chunkIds: ['chunk-1'],
  pageNumber: 3,
  section: '第一节 相关性',
  charStart: 0,
  charEnd: 9,
  quote: '相关性不等于因果性',
  fingerprint: 'sel-hash',
}

let context: AgentContextState = {
  selection: { goalId: null, documentId: null, learningUnitId: null },
  preview: null,
  loading: false,
  error: null,
  stale: false,
}

let run: unknown = null

vi.mock('@/lib/agent/use-agent-session', () => ({
  useAgentSession: () => ({ context, run }),
}))
vi.mock('@/lib/agent/session-store', () => ({
  agentSession: { setContext: vi.fn(), getSnapshot: vi.fn() },
}))
vi.mock('@/lib/api', () => ({ getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/goals', () => ({ listGoals: vi.fn() }))
vi.mock('@/lib/use-current-document-id', () => ({ useCurrentDocumentId: () => null }))

describe('Agent 学习上下文里的选段预览（#831）', () => {
  it('shows the verified selection preview exactly as it will be sent', () => {
    context = {
      selection: {
        goalId: null,
        documentId: null,
        learningUnitId: null,
        selection: {
          documentId: 'doc_1',
          learningUnitId: 'unit_1',
          contentRevisionId: 'rev_a',
          blockId: 'block-2',
          charStart: 0,
          charEnd: 9,
          quote: '相关性不等于因果性',
        },
      },
      preview: {
        goal: null,
        material: null,
        selection: SELECTION,
        stamp: { contextFingerprint: 'ctx', selectionFingerprint: 'sel-hash' },
      },
      loading: false,
      error: null,
      stale: false,
    }
    run = null

    render(<LearningContextSection />)

    const prepared = screen.getByTestId('agent-context-selection-prepared')
    expect(prepared).toHaveTextContent('准备发送的选段')
    expect(prepared).toHaveTextContent('推理讲义')
    expect(prepared).toHaveTextContent('第三节 相关性')
    expect(prepared).toHaveTextContent('修订 rev_a')
    expect(prepared).toHaveTextContent('段落 block-2')
    expect(prepared).toHaveTextContent('第 3 页')
    expect(prepared).toHaveTextContent('相关性不等于因果性')
    expect(screen.getByTestId('agent-context-summary')).toHaveTextContent('修订 rev_a')
  })

  it('shows the selection stored with the completed run as what was actually sent', () => {
    context = {
      selection: { goalId: null, documentId: null, learningUnitId: null },
      preview: null,
      loading: false,
      error: null,
      stale: false,
    }
    run = {
      run: {
        runId: 'run_1',
        state: 'completed',
        learningContext: { goal: null, material: null, selection: SELECTION, stamp: {} },
      },
    }

    render(<LearningContextSection />)

    const sent = screen.getByTestId('agent-context-selection-sent')
    expect(sent).toHaveTextContent('本轮实际发送的选段')
    expect(sent).toHaveTextContent('相关性不等于因果性')
    expect(sent).toHaveTextContent('修订 rev_a')
  })
})
