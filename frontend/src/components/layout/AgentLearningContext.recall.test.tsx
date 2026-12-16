import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { LearningContextSection } from './AgentLearningContext'
import type { AgentContextState } from '@/lib/agent/session-store'

const getMemoryControls = vi.hoisted(() => vi.fn())
const grantMemorySource = vi.hoisted(() => vi.fn())
const revokeMemorySource = vi.hoisted(() => vi.fn())
const setContext = vi.hoisted(() => vi.fn())

vi.mock('@/lib/clients/agent', () => ({
  getMemoryControls,
  grantMemorySource,
  revokeMemorySource,
}))
vi.mock('@/lib/agent/use-agent-session', () => ({
  useAgentSession: () => ({ context, run }),
}))
vi.mock('@/lib/agent/session-store', () => ({
  agentSession: { setContext, getSnapshot: vi.fn() },
}))
vi.mock('@/lib/api', () => ({ getLearningUnits: vi.fn() }))
vi.mock('@/lib/clients/goals', () => ({ listGoals: vi.fn() }))
vi.mock('@/lib/use-current-document-id', () => ({ useCurrentDocumentId: () => null }))

const RECALL = {
  state: 'recalled',
  candidates: [
    {
      kind: 'weakness_recurrence',
      ref: { domain: 'weakness_items', id: 'w-1', versionNo: null },
      matchedKeys: ['K1', 'K2'],
      scope: { documentId: 'doc-1', learningUnitId: 'unit-1' },
      occurredOn: '2026-01-01T00:00:00+00:00',
      summary: '《单元一》里「核心概念」这个点此前 2 次都没有答到。',
      provenance: {
        owner: 'storage.repositories.list_weakness_items',
        readAt: '2026-01-02T00:00:00+00:00',
        sourceState: 'ready',
      },
      verbatimAllowed: false,
      authorizedBy: 'explicit_grant',
    },
  ],
  recalledIds: ['weakness_items:w-1'],
  omitted: 0,
  omittedChars: 0,
  superseded: 0,
  readAt: '2026-01-02T00:00:00+00:00',
  budget: { items: 3, chars: 600 },
}

let context: AgentContextState = {
  selection: { goalId: null, documentId: null, learningUnitId: null },
  preview: {
    goal: null,
    material: null,
    recall: RECALL,
    stamp: { snapshotAt: '2026-01-02T00:00:00+00:00' },
  },
  loading: false,
  error: null,
  stale: false,
}
const run: unknown = null

beforeEach(() => {
  getMemoryControls.mockReset()
  grantMemorySource.mockReset()
  revokeMemorySource.mockReset()
  setContext.mockReset()
  getMemoryControls.mockResolvedValue({ scopeKey: 'scope-1', grants: [], revocations: [] })
  setContext.mockResolvedValue(undefined)
})

describe('Agent 学习上下文里的旧记录投影（A14）', () => {
  it('shows kind, summary, source ref, time and source state before sending', () => {
    render(<LearningContextSection />)

    const recall = screen.getByTestId('agent-recall-prepared')
    expect(recall).toHaveTextContent('只读投影，不是证据')
    expect(recall).toHaveTextContent('2 次都没有答到')
    expect(recall).toHaveTextContent('出处 weakness_items:w-1')
    expect(recall).toHaveTextContent('发生于 2026-01-01T00:00:00+00:00')
    expect(recall).toHaveTextContent('来源状态 ready')
    expect(recall).toHaveTextContent('已按当前范围显式授权')
  })

  it('renders the contract three states without calling none "unavailable"', () => {
    context = {
      ...context,
      preview: {
        goal: null,
        material: null,
        recall: { ...RECALL, state: 'none', candidates: [], recalledIds: [] },
        stamp: {},
      },
    }
    const { rerender } = render(<LearningContextSection />)
    expect(screen.getByTestId('agent-recall-none')).toHaveTextContent('本次没有可引用的旧记录')
    expect(screen.queryByTestId('agent-recall-unavailable')).toBeNull()

    context = {
      ...context,
      preview: {
        goal: null,
        material: null,
        recall: { ...RECALL, state: 'unavailable', candidates: [], recalledIds: [] },
        stamp: {},
      },
    }
    rerender(<LearningContextSection />)
    expect(screen.getByTestId('agent-recall-unavailable')).toHaveTextContent(
      '没有授权召回旧记录',
    )
  })

  it('lets the user disable one background and refreshes the same preview', async () => {
    revokeMemorySource.mockResolvedValue({
      id: 'memctl_1',
      action: 'revoke',
      scopeKey: '*',
      sourceRef: 'weakness_items:w-1',
      createdAt: '2026-01-02T00:00:00+00:00',
    })
    context = {
      selection: { goalId: null, documentId: 'doc-1', learningUnitId: 'unit-1' },
      preview: {
        goal: null,
        material: null,
        recall: RECALL,
        stamp: {},
      },
      loading: false,
      error: null,
      stale: false,
    }

    render(<LearningContextSection />)
    fireEvent.click(screen.getByTestId('agent-recall-revoke-weakness_items:w-1'))

    await waitFor(() =>
      expect(revokeMemorySource).toHaveBeenCalledWith('weakness_items:w-1'),
    )
    await waitFor(() => expect(setContext).toHaveBeenCalledWith(context.selection))
  })

  it('lets the user explicitly grant a source for the exact current scope', async () => {
    let controls = {
      scopeKey: 'scope-1',
      grants: [] as {
        id: string
        action: string
        scopeKey: string
        sourceRef: string
        createdAt: string
      }[],
      revocations: [],
    }
    getMemoryControls.mockImplementation(() => Promise.resolve(controls))
    grantMemorySource.mockImplementation((input: { sourceRef: string }) => {
      const item = {
        id: 'memctl_grant_1',
        action: 'grant',
        scopeKey: 'scope-1',
        sourceRef: input.sourceRef,
        createdAt: '2026-01-02T00:00:00+00:00',
      }
      controls = { ...controls, grants: [item] }
      return Promise.resolve(item)
    })
    context = {
      selection: { goalId: null, documentId: 'doc-1', learningUnitId: 'unit-1' },
      preview: {
        goal: null,
        material: null,
        recall: { ...RECALL, state: 'none', candidates: [], recalledIds: [] },
        stamp: {},
      },
      loading: false,
      error: null,
      stale: false,
    }

    render(<LearningContextSection />)

    await waitFor(() =>
      expect(getMemoryControls).toHaveBeenCalledWith({
        goalId: null,
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: null,
      }),
    )
    expect(screen.getByTestId('agent-memory-scope')).toHaveTextContent('单元 unit-1')
    expect(screen.getByTestId('agent-recall-none')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-recall-candidate')).toBeNull()
    expect(screen.queryByText(/weakness_items:w-9/)).toBeNull()

    fireEvent.change(screen.getByTestId('agent-memory-grant-ref'), {
      target: { value: ' weakness_items:w-9 ' },
    })
    fireEvent.click(screen.getByTestId('agent-memory-grant-submit'))

    await waitFor(() =>
      expect(grantMemorySource).toHaveBeenCalledWith({
        goalId: null,
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: null,
        sourceRef: 'weakness_items:w-9',
      }),
    )
    await waitFor(() => expect(setContext).toHaveBeenCalledWith(context.selection))
    await waitFor(() =>
      expect(screen.getByTestId('agent-memory-grant-status')).toHaveTextContent(
        '已按当前范围授权这条背景',
      ),
    )
    await waitFor(() =>
      expect(screen.getByTestId('agent-memory-grant-item')).toHaveAttribute(
        'data-source-ref',
        'weakness_items:w-9',
      ),
    )
  })

  it('clears a stale grant list when refreshing memory controls fails', async () => {
    const staleGrant = {
      id: 'memctl_grant_1',
      action: 'grant',
      scopeKey: 'scope-1',
      sourceRef: 'weakness_items:w-9',
      createdAt: '2026-01-02T00:00:00+00:00',
    }
    getMemoryControls
      .mockResolvedValueOnce({
        scopeKey: 'scope-1',
        grants: [staleGrant],
        revocations: [],
      })
      .mockRejectedValueOnce(new Error('读取记忆授权失败'))
    revokeMemorySource.mockResolvedValue({
      id: 'memctl_1',
      action: 'revoke',
      scopeKey: '*',
      sourceRef: 'weakness_items:w-1',
      createdAt: '2026-01-02T00:00:00+00:00',
    })
    context = {
      selection: { goalId: null, documentId: 'doc-1', learningUnitId: 'unit-1' },
      preview: {
        goal: null,
        material: null,
        recall: RECALL,
        stamp: {},
      },
      loading: false,
      error: null,
      stale: false,
    }

    render(<LearningContextSection />)
    await waitFor(() =>
      expect(screen.getByTestId('agent-memory-grant-item')).toHaveAttribute(
        'data-source-ref',
        'weakness_items:w-9',
      ),
    )

    fireEvent.click(screen.getByTestId('agent-recall-revoke-weakness_items:w-1'))

    await waitFor(() =>
      expect(screen.getByTestId('agent-memory-controls-error')).toHaveTextContent(
        '读取记忆授权失败',
      ),
    )
    expect(screen.queryByTestId('agent-memory-grant-item')).toBeNull()
    expect(screen.getByTestId('agent-memory-controls')).not.toHaveTextContent(
      'weakness_items:w-9',
    )
  })

  it('offers the explicit per-scope grant entry inside a thread scope', async () => {
    grantMemorySource.mockResolvedValue({
      id: 'memctl_grant_1',
      action: 'grant',
      scopeKey: 'scope-thread',
      sourceRef: 'study_threads:thr-src',
      createdAt: '2026-01-02T00:00:00+00:00',
    })
    context = {
      selection: {
        goalId: null,
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: 'thread-1',
      },
      preview: {
        goal: null,
        material: null,
        recall: null,
        stamp: {},
      },
      loading: false,
      error: null,
      stale: false,
    }

    render(<LearningContextSection />)
    await waitFor(() =>
      expect(getMemoryControls).toHaveBeenCalledWith({
        goalId: null,
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: 'thread-1',
      }),
    )
    expect(screen.queryByTestId('agent-memory-controls')).toBeNull()

    fireEvent.click(screen.getByTestId('agent-memory-controls-toggle'))
    expect(screen.getByTestId('agent-memory-scope')).toHaveTextContent(
      '学习线程 thread-1',
    )

    fireEvent.change(screen.getByTestId('agent-memory-grant-ref'), {
      target: { value: 'study_threads:thr-src' },
    })
    fireEvent.click(screen.getByTestId('agent-memory-grant-submit'))

    await waitFor(() =>
      expect(grantMemorySource).toHaveBeenCalledWith({
        goalId: null,
        documentId: 'doc-1',
        learningUnitId: 'unit-1',
        studyThreadId: 'thread-1',
        sourceRef: 'study_threads:thr-src',
      }),
    )
  })

  it('distinguishes an already-effective revoke from a preview refresh failure', async () => {
    revokeMemorySource.mockResolvedValue({
      id: 'memctl_1',
      action: 'revoke',
      scopeKey: '*',
      sourceRef: 'weakness_items:w-1',
      createdAt: '2026-01-02T00:00:00+00:00',
    })
    setContext.mockRejectedValueOnce(new Error('网络中断'))
    context = {
      selection: { goalId: null, documentId: 'doc-1', learningUnitId: 'unit-1' },
      preview: {
        goal: null,
        material: null,
        recall: RECALL,
        stamp: {},
      },
      loading: false,
      error: null,
      stale: false,
    }

    render(<LearningContextSection />)
    fireEvent.click(screen.getByTestId('agent-recall-revoke-weakness_items:w-1'))

    await waitFor(() =>
      expect(revokeMemorySource).toHaveBeenCalledWith('weakness_items:w-1'),
    )
    await waitFor(() =>
      expect(screen.getByTestId('agent-recall-revoke-error')).toHaveTextContent('已停用'),
    )
    expect(screen.getByTestId('agent-recall-revoke-error')).not.toHaveTextContent(
      '停用背景失败',
    )
  })
})
