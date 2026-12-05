import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
  ])('keeps the header and hides chips and input when model is $label', async ({ cap, reason }) => {
    getCapabilityMock.mockResolvedValue(cap)
    renderCoachPane()

    const banner = await screen.findByTestId('thread-coach-unavailable')
    expect(banner).toHaveAttribute('data-state', reason)
    expect(banner).toHaveTextContent(modelGuidance(reason).title)

    expect(screen.getByTestId('agent-context-badge')).toBeVisible()
    expect(screen.queryByRole('group', { name: '快捷问法' })).not.toBeInTheDocument()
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

  it('shows existing quick actions and input without the mode selector when model is ready', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    renderCoachPane()

    expect(await screen.findByLabelText('向 AI 教练提问或试讲你的想法')).toBeInTheDocument()
    expect(screen.getByRole('group', { name: '快捷问法' })).toBeInTheDocument()
    expect(screen.queryByRole('group', { name: '教学节奏' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^(先诊后教|直接拆解|独立试讲)$/ })).not.toBeInTheDocument()
    expect(screen.queryByTestId('thread-coach-unavailable')).not.toBeInTheDocument()
  })

  it('quick asks send that sentence and never switch the teaching mode (#174)', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    const sendSpy = vi.spyOn(agentSession, 'send').mockResolvedValue(true)
    renderCoachPane()

    const quickAsk = await screen.findByRole('group', { name: '快捷问法' })
    // 两排 chip 的差别必须在界面上说得出来：这一排直接发送，另一排只填空。
    const hint = screen.getByText(/直接发给教练/)
    expect(hint).toHaveTextContent('预设问题只填进输入框')
    expect(hint.id).toBe('thread-quick-ask-hint')
    expect(quickAsk).toHaveAttribute('aria-describedby', 'thread-quick-ask-hint')

    const modeBefore = agentSession.getSnapshot().teachingMode
    fireEvent.click(within(quickAsk).getByRole('button', { name: '给我看个例子' }))
    await waitFor(() => expect(sendSpy).toHaveBeenCalledTimes(1))
    // 用户要的是「看个例子」，不是「把教练切到直接讲解」：内部决策不进用户控件。
    expect(sendSpy.mock.calls[0]?.[0]).toMatch(/反例|对比例子/)
    expect(agentSession.getSnapshot().teachingMode).toBe(modeBefore)

    sendSpy.mockRestore()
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

  it('updates the read-only badge from the snapshot and keeps the diagram prompt readable', async () => {
    getCapabilityMock.mockResolvedValue({
      runtime_ready: true,
      profile_ready: true,
      credential_configured: true,
      reason: null,
      selectionReady: true,
    })
    const sendSpy = vi.spyOn(agentSession, 'send').mockResolvedValue(true)
    const snap = agentSession.getSnapshot()
    const snapshot = {
      ...snap,
      context: {
        ...snap.context,
        selection: { ...snap.context.selection, studyThreadId: 'thread-coach-1' },
        preview: {
          goal: null,
          material: {
            documentId: 'doc-1', learningUnitId: 'unit-1', contentRevisionId: 'rev-1',
            documentTitle: '测试资料', unitTitle: '相关与因果', excerpt: '原文',
            charCount: 2, truncated: false, unitStatus: 'ready', fingerprint: 'fp', limitChars: 1000, limitations: [],
          },
          learningState: { observed: { weaknesses: { items: [{ summary: '混淆充分和必要条件' }] } } },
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
            sourceState: 'ready',
            source: { chunkId: 'chunk-1' },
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
    }
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(snapshot)

    renderCoachPane()

    const badge = screen.getByTestId('agent-context-badge')
    expect(badge).toHaveTextContent('相关与因果 · 已定位段落 · 最近错因 混淆充分和必要条件')
    expect(within(badge).queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /同步最新内容/ })).not.toBeInTheDocument()

    snapSpy.mockReturnValue({ ...snapshot, context: { ...snapshot.context, preview: null } })
    act(() => agentSession.setTeachingMode('guided'))
    expect(badge).toHaveTextContent('未关联学习单元 · 未定位原文 · 暂无错因')

    const diagramBtn = screen.getByRole('button', { name: '生成互动图解卡' })
    fireEvent.click(diagramBtn)
    await waitFor(() => expect(sendSpy).toHaveBeenCalledTimes(1))
    expect(sendSpy.mock.calls[0]?.[0]).not.toMatch(/artifact\.create|OpenUI/)

    sendSpy.mockRestore()
    snapSpy.mockRestore()
  })
})
