import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentTranscript } from '@/components/layout/AgentTranscript'
import { AGENT_SESSION_STORAGE_KEY, agentSession } from '@/lib/agent/session-store'
import * as agent from '@/lib/clients/agent'
import { findOpenContentTab } from '@/lib/workspace/open-content'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    listMessages: vi.fn(),
    listConversationArtifacts: vi.fn(),
    getLearningContext: vi.fn(),
  }
})

vi.mock('@/components/study-thread/ThreadOpenUICard', () => ({
  ThreadOpenUICard: ({ artifactId, threadId }: { artifactId: string; threadId?: string }) => (
    <div
      data-testid="inline-thread-openui-card"
      data-artifact-id={artifactId}
      data-thread-id={threadId ?? ''}
    />
  ),
}))

const listMessages = vi.mocked(agent.listMessages)
const listConversationArtifacts = vi.mocked(agent.listConversationArtifacts)

function rememberConversation(conversationId: string) {
  localStorage.setItem(
    AGENT_SESSION_STORAGE_KEY,
    JSON.stringify({
      conversationId,
      runId: null,
      selection: { goalId: null, documentId: null, learningUnitId: null },
    }),
  )
}

function renderTranscript() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <AgentTranscript focusToken={0} />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  localStorage.clear()
  agentSession.reset()
  workspaceStore.reset()
  listMessages.mockResolvedValue({
    conversationId: 'conv_1',
    messages: [],
    nextCursor: 0,
    hasMore: false,
  })
  listConversationArtifacts.mockResolvedValue([])
})

describe('对话流里的教练卡（#762）', () => {
  it('默认收起，一键展开后才渲染可操作的 OpenUI 卡，也能在中央打开', async () => {
    rememberConversation('conv_1')
    listMessages.mockResolvedValue({
      conversationId: 'conv_1',
      messages: [
        {
          id: 'msg_1',
          conversationId: 'conv_1',
          seq: 1,
          role: 'assistant',
          content: '给你一张对照卡。',
          refs: [
            { kind: 'agent_run', runId: 'run_1', state: 'completed' },
            {
              kind: 'artifact',
              artifactId: 'art_1',
              title: '二分查找对比',
              artifactKind: 'openui',
              rendererKind: 'openui',
              revision: 1,
            },
          ],
          createdAt: null,
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    listConversationArtifacts.mockResolvedValue([
      {
        artifactId: 'art_1',
        kind: 'artifact',
        artifactKind: 'openui',
        rendererKind: 'openui',
        title: '二分查找对比',
        revision: 1,
      },
    ])
    await agentSession.recover()

    renderTranscript()

    const card = screen.getByTestId('agent-conversation-artifact-1')
    expect(card).toHaveAttribute('data-artifact-id', 'art_1')
    expect(card).toHaveTextContent('二分查找对比')
    const toggle = screen.getByTestId('agent-conversation-artifact-toggle-1')
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByTestId('inline-thread-openui-card')).not.toBeInTheDocument()

    fireEvent.click(toggle)

    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const inlineCard = await screen.findByTestId('inline-thread-openui-card')
    expect(inlineCard).toHaveAttribute('data-artifact-id', 'art_1')
    expect(screen.getByTestId('agent-conversation-artifact-body-1')).toContainElement(inlineCard)

    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByTestId('inline-thread-openui-card')).not.toBeInTheDocument()

    fireEvent.click(screen.getByTestId('agent-conversation-artifact-open-1'))
    expect(findOpenContentTab({ kind: 'openui', id: 'art_1' })).not.toBeNull()
  })

  it('刷新后旧库消息没有 card refs 时仍从 list_artifact_refs 窄投影恢复卡片', async () => {
    rememberConversation('conv_old')
    listMessages.mockResolvedValue({
      conversationId: 'conv_old',
      messages: [
        {
          id: 'msg_old',
          conversationId: 'conv_old',
          seq: 1,
          role: 'assistant',
          content: '这是之前的回复。',
          refs: [{ kind: 'agent_run', runId: 'run_old', state: 'completed' }],
          createdAt: null,
        },
      ],
      nextCursor: 1,
      hasMore: false,
    })
    listConversationArtifacts.mockResolvedValue([
      {
        artifactId: 'art_projected',
        kind: 'artifact',
        artifactKind: 'openui',
        rendererKind: 'openui',
        title: '旧库里的卡',
        revision: 1,
      },
    ])

    await agentSession.recover()
    expect(listConversationArtifacts).toHaveBeenCalledWith('conv_old')

    renderTranscript()

    const card = screen.getByTestId('agent-conversation-artifact-1')
    expect(card).toHaveAttribute('data-artifact-id', 'art_projected')
    fireEvent.click(screen.getByTestId('agent-conversation-artifact-toggle-1'))
    expect(await screen.findByTestId('inline-thread-openui-card')).toHaveAttribute(
      'data-artifact-id',
      'art_projected',
    )
  })
})
