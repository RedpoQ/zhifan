import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { ThreadCoachPane } from '@/components/study-thread/ThreadCoachPane'
import { agentSession } from '@/lib/agent/session-store'
import { getAgentCapability, type AgentCapability } from '@/lib/clients/agent'
import { MODEL_GUIDANCE_SETTINGS_TAB, modelGuidance } from '@/lib/model-guidance'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return {
    ...actual,
    getAgentCapability: vi.fn(),
  }
})

const getCapabilityMock = vi.mocked(getAgentCapability)

function renderCoachPane(onPrepareSend = vi.fn().mockResolvedValue(undefined)) {
  return render(
    <MemoryRouter>
      <ThreadCoachPane
        threadId="thread-coach-1"
        onPrepareSend={onPrepareSend}
        onStartNewConditionChallenge={vi.fn().mockResolvedValue(undefined)}
        onCaptureCheckpoint={vi.fn()}
      />
    </MemoryRouter>,
  )
}

describe('ThreadCoachPane readiness gating (#157)', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    agentSession.reset()
  })

  it.each<{
    label: string
    cap: AgentCapability
    reason: 'no_runtime' | 'no_profile' | 'no_active_provider' | 'no_credential'
  }>([
    {
      label: 'no_runtime',
      cap: { runtime_ready: false, profile_ready: false, credential_configured: false, reason: 'no_runtime' },
      reason: 'no_runtime',
    },
    {
      label: 'no_profile',
      cap: { runtime_ready: true, profile_ready: false, credential_configured: false, reason: 'no_profile' },
      reason: 'no_profile',
    },
    {
      label: 'no_active_provider',
      cap: {
        runtime_ready: true,
        profile_ready: true,
        credential_configured: false,
        reason: 'no_active_provider',
        selectionReady: false,
      },
      reason: 'no_active_provider',
    },
    {
      label: 'no_credential',
      cap: { runtime_ready: true, profile_ready: true, credential_configured: false, reason: 'no_credential' },
      reason: 'no_credential',
    },
  ])('collapses mode toggles, chips, and input when model is $label', async ({ cap, reason }) => {
    getCapabilityMock.mockResolvedValue(cap)
    renderCoachPane()

    const banner = await screen.findByTestId('thread-coach-unavailable')
    expect(banner).toHaveAttribute('data-state', reason)
    expect(banner).toHaveTextContent(modelGuidance(reason).title)

    expect(screen.queryByRole('group', { name: '教学节奏' })).not.toBeInTheDocument()
    expect(screen.queryByLabelText('快捷教学切换')).not.toBeInTheDocument()
    expect(screen.queryByRole('textbox')).not.toBeInTheDocument()

    const action = modelGuidance(reason).action
    if (action) {
      const link = within(banner).getByRole('link', { name: action })
      expect(link).toHaveAttribute('href', `/settings?tab=${MODEL_GUIDANCE_SETTINGS_TAB}`)
      expect(link.className).toContain('bg-[var(--primary)]')
    } else {
      expect(within(banner).queryByRole('link')).toBeNull()
    }
  })

  it('shows teaching modes, quick chips, and input when model is ready', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    renderCoachPane()

    expect(await screen.findByRole('group', { name: '教学节奏' })).toBeInTheDocument()
    expect(screen.getByLabelText('快捷教学切换')).toBeInTheDocument()
    expect(screen.getByLabelText('向 AI 教练提问或试讲你的想法')).toBeInTheDocument()
    expect(screen.queryByTestId('thread-coach-unavailable')).not.toBeInTheDocument()
  })

  it('submits on Ctrl+Enter / Meta+Enter while ignoring IME composition (#162)', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    const sendSpy = vi.spyOn(agentSession, 'send').mockResolvedValue(true)
    const onPrepareSend = vi.fn().mockResolvedValue(undefined)
    renderCoachPane(onPrepareSend)

    const textarea = await screen.findByLabelText('向 AI 教练提问或试讲你的想法')
    fireEvent.change(textarea, { target: { value: '请检查边界条件' } })

    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true, isComposing: true })
    expect(onPrepareSend).not.toHaveBeenCalled()
    expect(sendSpy).not.toHaveBeenCalled()

    fireEvent.keyDown(textarea, { key: 'Enter', ctrlKey: true })
    await waitFor(() => expect(sendSpy).toHaveBeenCalledWith('请检查边界条件'))

    fireEvent.change(textarea, { target: { value: '再用 Cmd+Enter 发一次' } })
    fireEvent.keyDown(textarea, { key: 'Enter', metaKey: true })
    await waitFor(() => expect(sendSpy).toHaveBeenCalledWith('再用 Cmd+Enter 发一次'))
    sendSpy.mockRestore()
  })

  it('uses an enlarged touch target for 记为经过 (#162)', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    const snap = agentSession.getSnapshot()
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue({
      ...snap,
      messages: [
        {
          id: 'msg-coach-1',
          seq: 1,
          role: 'assistant',
          content: '这里是一个关键边界。',
          refs: [],
          createdAt: '2026-11-25T00:00:00Z',
        },
      ],
    })
    renderCoachPane()

    const captureBtn = await screen.findByRole('button', { name: '记为经过' })
    expect(captureBtn.className).toContain('min-h-11')
    expect(captureBtn.className).toContain('sm:min-h-9')
    expect(captureBtn.className).not.toContain('min-h-6')
    snapSpy.mockRestore()
  })

  it('uses learner-facing context sync copy and diagram card prompt without internal tool names', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    const sendSpy = vi.spyOn(agentSession, 'send').mockResolvedValue(true)
    const snap = agentSession.getSnapshot()
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue({
      ...snap,
      context: {
        ...snap.context,
        preview: {
          goal: null,
          material: null,
          stamp: { snapshotAt: '2026-11-25T00:00:00Z' },
          thread: {
            id: 'thread-coach-1',
            revision: 4,
            updatedAt: null,
            conversationId: 'conv-1',
            title: '测试课题',
            problemStatement: '梳理核心边界',
            checkpointSummary: null,
            nextAction: null,
            sourceState: 'unbound',
            source: null,
            noteId: 'note-1',
            noteState: 'ready',
            note: {
              noteId: 'note-1',
              state: 'ready',
              revision: 2,
              title: '草稿',
              excerpt: '内容',
              truncated: false,
              fingerprint: 'fp',
              limitChars: 1000,
            },
            checkpoints: [],
            omittedCheckpoints: 0,
            checkpointLimit: 20,
          },
        },
      },
    })

    renderCoachPane()

    const statusBar = await screen.findByTestId('thread-coach-context-status')
    expect(statusBar).toHaveTextContent('教练已同步当前课题与最新草稿')
    expect(statusBar.textContent).not.toMatch(/教练已挂载|rev\./)
    expect(screen.getByRole('button', { name: '同步最新内容' })).toBeInTheDocument()

    const diagramBtn = screen.getByRole('button', { name: '生成互动图解卡' })
    fireEvent.click(diagramBtn)
    await waitFor(() => expect(sendSpy).toHaveBeenCalledTimes(1))
    expect(sendSpy.mock.calls[0]?.[0]).not.toMatch(/artifact\.create|OpenUI/)

    sendSpy.mockRestore()
    snapSpy.mockRestore()
  })
})
