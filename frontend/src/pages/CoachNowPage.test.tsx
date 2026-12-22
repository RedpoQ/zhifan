import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { CoachNowPage } from '@/pages/CoachNowPage'
import { getStudySelection, getTodayReviews, type StudySelection } from '@/lib/clients/release'
import { listTodayChecks } from '@/lib/clients/review'
import { listStudyThreads } from '@/lib/clients/study-threads'
import { createAppRoutes } from '@/routes/app-routes'
import { matchRoutes } from 'react-router-dom'
import { pageTitleForPath } from '@/lib/routes'
import { workspaceStore } from '@/lib/workspace/workspace-store'

vi.mock('@/lib/version', () => ({
  APP_VERSION: 'v-test',
  APP_CHANNEL: 'alpha',
  APP_DISPLAY_VERSION: 'v-test',
}))
vi.mock('@/lib/clients/release', () => ({
  getTodayReviews: vi.fn(),
  getStudySelection: vi.fn(),
}))
vi.mock('@/lib/clients/review', () => ({ listTodayChecks: vi.fn() }))
vi.mock('@/lib/clients/study-threads', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/study-threads')>()
  return { ...actual, listStudyThreads: vi.fn() }
})
// 卡片本身有自己的渲染与宿主测试。这里把它换成可识别的占位：本页**不应该**渲染它，
// 因为工作区的 `WorkspaceHost` 已经把同一张卡挂载了一次（第二份会让同一份
// viewState 与提交状态被两个适配器同时写）。如果以后有人把卡片重新内联进本页，
// 这个占位就会出现在 DOM 里，测试立刻变红。
vi.mock('@/components/study-thread/ThreadOpenUICard', () => ({
  ThreadOpenUICard: ({ artifactId }: { artifactId: string }) => (
    <div data-testid="thread-openui-card">{artifactId}</div>
  ),
}))

const dueMock = vi.mocked(getTodayReviews)
const selectionMock = vi.mocked(getStudySelection)
const checksMock = vi.mocked(listTodayChecks)
const threadsMock = vi.mocked(listStudyThreads)

function makeSelection(overrides: Partial<StudySelection> = {}): StudySelection {
  return {
    selectionVersion: 'zhifan_study_selection_v1',
    readOnly: true,
    status: 'unknown',
    mode: 'unknown',
    choice: null,
    reasonCodes: ['insufficient_basis'],
    items: [],
    limitations: [],
    ...overrides,
  }
}

function dueItem(cardId: string, unitTitle: string) {
  return {
    cardId,
    targetKind: 'unit' as const,
    learningUnitId: cardId,
    objectiveVersionId: null,
    unitTitle,
    dueAt: '2026-12-11T00:00:00+00:00',
    coverage: null,
    materialState: 'current' as const,
  }
}

function emptySources() {
  dueMock.mockResolvedValue({
    items: [], remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
  })
  checksMock.mockResolvedValue([])
  threadsMock.mockResolvedValue({ threads: [], nextCursor: null })
  selectionMock.mockResolvedValue(makeSelection())
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/coach/now']}>
      <CoachNowPage />
    </MemoryRouter>,
  )
}

function openTabCount(): number {
  const { layout } = workspaceStore.getSnapshot()
  return Object.values(layout.panes).reduce((total, pane) => total + pane.tabs.length, 0)
}

beforeEach(() => {
  dueMock.mockReset()
  checksMock.mockReset()
  threadsMock.mockReset()
  selectionMock.mockReset()
  // 默认「没有依据」：这些用例说的是其余三个来源，不额外断言优先级。
  selectionMock.mockResolvedValue(makeSelection())
  workspaceStore.reset()
})

afterEach(() => {
  workspaceStore.reset()
})

describe('CoachNowPage', () => {
  it('registers /coach/now inside the shell with its own title', () => {
    const matches = matchRoutes(createAppRoutes(), '/coach/now')!
    expect(matches[0].route.path).toBe('/')
    expect(matches[1].route.path).toBe('coach/now')
    expect(pageTitleForPath('/coach/now')).toBe('现在')
  })

  it('排出来源真实存在的 3–5 个动作，并指向各自的深链', async () => {
    dueMock.mockResolvedValue({
      items: [
        {
          cardId: 'card-1',
          targetKind: 'unit',
          learningUnitId: 'unit-1',
          objectiveVersionId: null,
          unitTitle: '图 3',
          dueAt: '2026-12-11T00:00:00+00:00',
          coverage: null,
          materialState: 'current',
        },
      ],
      remainingToday: 0,
      deferredReason: null,
      recoverableItems: [], needsReviewItems: [],
    })
    checksMock.mockResolvedValue([])
    threadsMock.mockResolvedValue({
      threads: [
        {
          id: 'thread-1',
          title: '讲清因果链',
          problemStatement: '讲清图 3 的因果链',
          checkpointSummary: null,
          nextAction: '对照原文复述一遍',
          revision: 2,
          sourceRef: null,
          noteId: null,
          conversationId: null,
          reviewSessionId: null,
          objectiveVersionId: null,
          createdAt: '2026-12-10T00:00:00+00:00',
          updatedAt: '2026-12-10T00:00:00+00:00',
          schedule: null,
        },
      ],
      nextCursor: null,
    })

    renderPage()

    expect(await screen.findByTestId('coach-now-plan')).toBeInTheDocument()
    // 标题只写在一处：窗口/导航标题取自 `ROUTE_TITLES`，H1 取自页面。两边必须同词，
    // 这里把两者绑在一起（当初是 `教练` 对 `现在`）。
    expect(
      screen.getByRole('heading', { level: 1, name: pageTitleForPath('/coach/now') }),
    ).toBeInTheDocument()
    const actions = screen.getAllByRole('listitem')
    expect(actions).toHaveLength(3)
    expect(screen.getByTestId('coach-now-action-due-review')).toHaveTextContent('图 3')
    expect(screen.getByTestId('coach-now-action-continue-thread')).toHaveTextContent(
      '讲清因果链',
    )
    expect(screen.getByTestId('coach-now-action-wrap-up')).toBeInTheDocument()
    // 每个动作都有可点的真实落点，且每条链接的 name 能自己说明要做哪件事：
    // 全都叫「开始」时，按可访问名只能拿到第一个。
    const links = screen.getAllByRole('link', { name: /^开始：/ })
    expect(links.map((link) => link.getAttribute('href'))).toEqual([
      '/review/due/card-1',
      '/threads/thread-1',
      '/notes',
    ])
    const names = links.map((link) => link.getAttribute('aria-label'))
    expect(names).toEqual([
      '开始：复查「图 3」',
      '开始：继续「讲清因果链」',
      '开始：用一句话记下今天学到的',
    ])
    expect(new Set(names).size).toBe(names.length)
  })

  it('没有任何真实事项时只给一个开始入口，不虚构清单', async () => {
    emptySources()

    renderPage()

    expect(await screen.findByTestId('coach-now-action-onboarding')).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(1)
  })

  it('部分来源读不到时点名缺了哪一块，其余动作照常给出', async () => {
    emptySources()
    dueMock.mockRejectedValue(new Error('HTTP 502'))

    renderPage()

    const partial = await screen.findByTestId('coach-now-partial')
    expect(partial).toHaveTextContent('到期复查')
    expect(screen.getByTestId('coach-now-plan')).toBeInTheDocument()
  })

  it('四个来源都读不到时才报错，并给出重试', async () => {
    dueMock.mockRejectedValue(new Error('boom'))
    checksMock.mockRejectedValue(new Error('boom'))
    threadsMock.mockRejectedValue(new Error('boom'))
    selectionMock.mockRejectedValue(new Error('boom'))

    renderPage()

    const alert = await screen.findByTestId('coach-now-error')
    expect(alert).toHaveTextContent('读不到今天的学习事项')
    expect(screen.getByRole('button', { name: /重新读取/ })).toBeInTheDocument()
  })

  it('按后端选择投影的顺序排第一个动作，并显示它的优先依据（#1183）', async () => {
    emptySources()
    dueMock.mockResolvedValue({
      items: [dueItem('card-training', '未释放单元'), dueItem('card-retention', '已释放单元')],
      remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    // 与 backend/tests/test_study_selection.py 的积压恢复同形：choice 是 retention，
    // 后端已把 retention 排到 items 最前，前端照抄这个顺序。
    selectionMock.mockResolvedValue(makeSelection({
      status: 'known',
      mode: 'backlog_recovery',
      choice: 'retention',
      reasonCodes: ['interruption_backlog_recovery', 'retention_preferred'],
      items: [
        {
          cardId: 'card-retention', unitTitle: '已释放单元', dueAt: '2026-12-11T00:00:00+00:00',
          activityKind: 'retention', reasonCodes: ['released_retention_review'],
        },
        {
          cardId: 'card-training', unitTitle: '未释放单元', dueAt: '2026-12-11T00:00:00+00:00',
          activityKind: 'training', reasonCodes: ['unreleased_material_training'],
        },
      ],
    }))

    renderPage()

    const plan = await screen.findByTestId('coach-now-plan')
    expect(within(plan).getAllByRole('listitem')[0]).toHaveTextContent('已释放单元')
    expect(screen.getByTestId('coach-now-selection-basis'))
      .toHaveTextContent('优先依据：停了两周以上，先恢复；先做保持')
  })

  it('选择投影单独读不到时只点名这一块，计划不声称优先', async () => {
    emptySources()
    dueMock.mockResolvedValue({
      items: [dueItem('card-1', '图 3')],
      remainingToday: 0, deferredReason: null, recoverableItems: [], needsReviewItems: [],
    })
    selectionMock.mockRejectedValue(new Error('HTTP 502'))

    renderPage()

    const partial = await screen.findByTestId('coach-now-partial')
    expect(partial).toHaveTextContent('学习选择')
    expect(await screen.findByTestId('coach-now-action-due-review')).toHaveTextContent('图 3')
    expect(screen.queryByTestId('coach-now-selection-basis')).not.toBeInTheDocument()
  })

  it('工作区里开着的交互卡不在本页重复挂载，只给回工作区的入口', async () => {
    emptySources()
    workspaceStore.openTab({ kind: 'openui', id: 'artifact-1' })

    renderPage()

    const pointer = await screen.findByTestId('coach-now-card-pointer')
    expect(pointer).toHaveTextContent('本页不重复渲染')
    // 同一张卡只能由工作区挂载一次。
    expect(screen.queryByTestId('thread-openui-card')).not.toBeInTheDocument()

    const before = openTabCount()
    fireEvent.click(screen.getByRole('button', { name: /去工作区看这张卡/ }))
    // 只聚焦已经开着的标签，不新增第二个。
    expect(openTabCount()).toBe(before)
  })

  it('没有开着的交互卡时说明它从哪里来，而不是画一张假卡', async () => {
    emptySources()

    renderPage()

    await screen.findByTestId('coach-now-plan')
    expect(screen.queryByTestId('thread-openui-card')).not.toBeInTheDocument()
    expect(screen.getByText(/还没有打开中的交互卡/)).toBeInTheDocument()
  })
})
