import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { agentSession } from '@/lib/agent/session-store'
import { AgentTranscript } from './AgentTranscript'

vi.mock('@/lib/agent/use-agent-session', () => ({
  useAgentSession: vi.fn(),
  coachThreadReady: () => true,
}))

vi.mock('@/components/layout/use-agent-thread-scope', () => ({
  useAgentThreadScope: () => ({
    inThread: false,
    threadId: null,
    activeThreadMatches: false,
    switchingThread: false,
  }),
}))

vi.mock('@/components/layout/use-artifact-titles', () => ({
  useConversationArtifactRefs: () => [],
}))

vi.mock('@/components/layout/AgentThreadNotices', () => ({
  AgentThreadNotices: () => null,
}))

import { useAgentSession } from '@/lib/agent/use-agent-session'

const mockUseAgentSession = vi.mocked(useAgentSession)

function makeSession({
  runId = 'run-1',
  state = 'running',
  reply = '',
}: {
  runId?: string
  state?: 'queued' | 'running' | 'completed' | 'cancelled'
  reply?: string
  canStop?: boolean
}) {
  return {
    messages: [],
    transcriptError: null,
    restoring: false,
    conversationId: 'conv-1',
    run: {
      runId,
      state,
      eventsComplete: state === 'completed',
      error: null,
      events: reply ? [{ type: 'text_delta', payload: { text: reply } }] : [],
      run: {
        id: runId,
        conversationId: 'conv-1',
        state,
      },
    },
    sending: state === 'running' || state === 'queued',
    context: { selection: { studyThreadId: null } },
    activeReviewBasis: null,
    toolActions: [],
    actionFeedback: null,
    note: null,
    error: null,
    blockedRunId: null,
    teachingMode: 'coach',
    artifactIds: [],
  } as unknown as ReturnType<typeof useAgentSession>
}

describe('AgentTranscript thinking elapsed timer (#1216)', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    vi.spyOn(agentSession, 'send').mockResolvedValue(undefined as never)
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
  })

  it('shows elapsed seconds while waiting for the first reply token and escalates copy at 10s', () => {
    mockUseAgentSession.mockReturnValue(makeSession({ state: 'running', reply: '' }))
    render(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )

    expect(screen.queryByTestId('agent-run-elapsed')).toBeNull()

    act(() => {
      vi.advanceTimersByTime(3000)
    })
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('已用 3s')
    expect(screen.getByTestId('agent-run-elapsed')).not.toHaveTextContent('可随时停止')

    act(() => {
      vi.advanceTimersByTime(7000)
    })
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('已用 10s')
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('模型思考中，可随时停止')
  })

  it('hides and cleans up elapsed timer once streaming text arrives or run reaches terminal state', () => {
    mockUseAgentSession.mockReturnValue(makeSession({ state: 'running', reply: '' }))
    const { rerender } = render(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )

    act(() => {
      vi.advanceTimersByTime(2000)
    })
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('已用 2s')

    mockUseAgentSession.mockReturnValue(makeSession({ state: 'running', reply: '第一句回复' }))
    rerender(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('agent-run-elapsed')).toBeNull()

    mockUseAgentSession.mockReturnValue(makeSession({ state: 'completed', reply: '', canStop: false }))
    rerender(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('agent-run-elapsed')).toBeNull()
  })

  it('resets elapsed counter when runId changes', () => {
    mockUseAgentSession.mockReturnValue(makeSession({ runId: 'run-1', state: 'running', reply: '' }))
    const { rerender } = render(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )

    act(() => {
      vi.advanceTimersByTime(5000)
    })
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('已用 5s')

    mockUseAgentSession.mockReturnValue(makeSession({ runId: 'run-2', state: 'running', reply: '' }))
    rerender(
      <MemoryRouter>
        <AgentTranscript focusToken={0} />
      </MemoryRouter>,
    )
    expect(screen.queryByTestId('agent-run-elapsed')).toBeNull()

    act(() => {
      vi.advanceTimersByTime(1000)
    })
    expect(screen.getByTestId('agent-run-elapsed')).toHaveTextContent('已用 1s')
  })
})
