import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { AgentArtifactAnchors } from '@/components/layout/AgentThreadNotices'
import { agentSession } from '@/lib/agent/session-store'
import { listConversationArtifacts } from '@/lib/clients/agent'
import { threadWorkbenchBridge } from '@/lib/study-thread/thread-workbench-bridge'

vi.mock('@/lib/clients/agent', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/agent')>()
  return { ...actual, listConversationArtifacts: vi.fn() }
})

const listArtifactsMock = vi.mocked(listConversationArtifacts)

/** 线程内快照：本对话有两份图解。 */
function threadSnapshot(overrides: Record<string, unknown> = {}) {
  const snap = agentSession.getSnapshot()
  return {
    ...snap,
    conversationId: 'conv-1',
    artifactIds: ['art_a', 'art_b'],
    context: {
      ...snap.context,
      selection: { ...snap.context.selection, studyThreadId: 'thread-1' },
    },
    ...overrides,
  }
}

function renderAnchors(path = '/threads/thread-1') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AgentArtifactAnchors />
    </MemoryRouter>,
  )
}

describe('右栏图解入口（#217）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    agentSession.reset()
    threadWorkbenchBridge.resetForTests()
    listArtifactsMock.mockResolvedValue([])
  })

  it('每份工件一行入口，点击把中央定位到准确的那一份', async () => {
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )
    const markSpy = vi.spyOn(agentSession, 'markArtifactsViewed')

    renderAnchors()

    const first = screen.getByTestId('agent-artifact-anchor-1')
    const second = screen.getByTestId('agent-artifact-anchor-2')
    expect(first).toHaveAttribute('data-artifact-id', 'art_a')
    expect(second).toHaveAttribute('data-artifact-id', 'art_b')

    fireEvent.click(second)

    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBe('art_b')
    expect(threadWorkbenchBridge.getTabForThread('thread-1')).toBe('explainer')
    // 只有用户点击才清未读，入口自己不会替用户决定「看过了」。
    expect(markSpy).toHaveBeenCalledTimes(1)

    fireEvent.click(first)
    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBe('art_a')

    markSpy.mockRestore()
    snapSpy.mockRestore()
  })

  it('用会话窄投影的标题当标签，读不到标题就只写序号', async () => {
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'art_a', artifactKind: 'openui', title: '二级页表对比' },
      { artifactId: 'art_b', artifactKind: 'openui', title: '  ' },
    ])
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    await waitFor(() => {
      expect(screen.getByTestId('agent-artifact-anchor-1')).toHaveTextContent('二级页表对比')
    })
    expect(screen.getByTestId('agent-artifact-anchor-2')).toHaveTextContent('图解 2')
    expect(screen.getByTestId('agent-artifact-anchor-2')).not.toHaveTextContent('图解 2：')

    snapSpy.mockRestore()
  })

  it('标题读不到不影响入口：仍然可以定位到工件', async () => {
    listArtifactsMock.mockRejectedValue(new Error('窄投影读取失败'))
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    fireEvent.click(screen.getByTestId('agent-artifact-anchor-2'))
    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBe('art_b')

    snapSpy.mockRestore()
  })

  it('入口是真按钮，可用键盘聚焦并回车打开', async () => {
    const user = userEvent.setup()
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    const first = screen.getByTestId('agent-artifact-anchor-1')
    expect(first.tagName).toBe('BUTTON')
    expect(first).toHaveAccessibleName(/在副栏打开图解 1/)

    await user.tab()
    expect(first).toHaveFocus()
    await user.keyboard('{Enter}')

    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBe('art_a')

    snapSpy.mockRestore()
  })

  it('新工件到达时不抢焦：入口只出现在右栏，不改中央视图', async () => {
    threadWorkbenchBridge.switchTab('thread-1', 'draft')
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    expect(screen.getByTestId('agent-artifact-anchors')).toBeInTheDocument()
    expect(threadWorkbenchBridge.getTabForThread('thread-1')).toBe('draft')
    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBeNull()

    snapSpy.mockRestore()
  })

  it('刷新后从会话事实恢复入口（不依赖实时事件）', async () => {
    // 没有任何在途 run：artifacts 只来自服务端恢复的投影。
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot({ run: null }) as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    expect(screen.getAllByRole('button')).toHaveLength(2)
    fireEvent.click(screen.getByTestId('agent-artifact-anchor-1'))
    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBe('art_a')

    snapSpy.mockRestore()
  })

  it('没有工件时不渲染任何入口', () => {
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot({ artifactIds: [] }) as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()

    snapSpy.mockRestore()
  })

  it('工件很多时入口在独立滚动区里，不挤占教练正文', () => {
    const many = Array.from({ length: 28 }, (_, index) => `art_${index + 1}`)
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot({ artifactIds: many }) as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    // 28 条全在列表里（滚动可达，不删减），但列表自己有界，不把下面的面板撑走。
    expect(screen.getByTestId('agent-artifact-anchor-count')).toHaveTextContent('共 28 份')
    const list = screen.getByTestId('agent-artifact-anchor-list')
    expect(list.className).toContain('overflow-y-auto')
    expect(list.className).toMatch(/max-h-\[/)
    expect(within(list).getAllByRole('button')).toHaveLength(28)
    expect(screen.getByTestId('agent-artifact-anchors')).toContainElement(list)

    snapSpy.mockRestore()
  })

  it('离开线程时，绑定释放前不把线程卡当成全局入口', () => {
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )
    try {
      renderAnchors('/')
      expect(screen.queryAllByRole('button')).toHaveLength(0)
      expect(listArtifactsMock).not.toHaveBeenCalled()
    } finally {
      snapSpy.mockRestore()
    }
  })

  it('非线程场景保留工作区打开入口', async () => {
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue({
      ...threadSnapshot(),
      context: {
        ...agentSession.getSnapshot().context,
        selection: { ...agentSession.getSnapshot().context.selection, studyThreadId: null },
      },
    } as ReturnType<typeof agentSession.getSnapshot>)

    renderAnchors('/')

    expect(await screen.findByTestId('agent-open-artifact')).toBeInTheDocument()
    expect(screen.queryByTestId('agent-artifact-anchors')).not.toBeInTheDocument()

    snapSpy.mockRestore()
  })

  it('区分类型与版本，展示选中态并支持再次点击关闭副栏（#1058）', async () => {
    listArtifactsMock.mockResolvedValue([
      { artifactId: 'art_a', artifactKind: 'openui', rendererKind: 'openui', title: '二分查找对比', revision: 2 },
      { artifactId: 'art_b', artifactKind: 'interactive_html', rendererKind: 'interactive_html', title: ' ', revision: 1 },
    ])
    const snapSpy = vi.spyOn(agentSession, 'getSnapshot').mockReturnValue(
      threadSnapshot() as ReturnType<typeof agentSession.getSnapshot>,
    )

    renderAnchors()

    const first = await screen.findByTestId('agent-artifact-anchor-1')
    const second = await screen.findByTestId('agent-artifact-anchor-2')
    await waitFor(() => {
      expect(first).toHaveTextContent('交互卡 · v2')
      expect(second).toHaveTextContent('讲解图解 · v1')
    })
    expect(second).toHaveTextContent('图解 2')
    expect(first).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(first)
    expect(first).toHaveAttribute('data-selected', 'true')
    expect(first).toHaveAttribute('aria-pressed', 'true')
    expect(first).toHaveTextContent('关闭副栏')
    expect(second).toHaveTextContent('打开副栏')

    fireEvent.click(first)
    expect(threadWorkbenchBridge.getArtifactAnchor('thread-1')).toBeNull()
    expect(first).toHaveAttribute('data-selected', 'false')
    snapSpy.mockRestore()
  })
})
