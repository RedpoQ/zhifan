import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  CompletionConfirmation,
  CompletionConfirmationWrite,
  GoalDetail,
  GoalProgress,
  GoalSummary,
} from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'
import { GoalsPage } from './GoalsPage'

/**
 * 完成条件「重新确认」按钮的接线（ADR 2026-11-08 方案 A 的前端一步）。
 *
 * 只 mock 客户端边界；页面的规则留下来受测：
 * - 只有 `reconfirm_required` 有按钮，`unknown` / `confirmed` 连禁用占位都没有；
 * - 点击先 GET Detail 拿版本号，再把它原样作为 `expectedIntentVersionNo` 发出去；
 * - 成功以响应里的 `goal` 为准；409 / 404 / 422 / 网络一律不显示成功；
 * - 飞行中再点不会发出第二个请求。
 */
vi.mock('@/lib/clients/goals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/goals')>()
  return {
    ...actual,
    listGoals: vi.fn(),
    getGoal: vi.fn(),
    createGoal: vi.fn(),
    changeGoalLifecycle: vi.fn(),
    confirmGoalCompletion: vi.fn(),
    createGoalCapability: vi.fn(),
    createGoalPhase: vi.fn(),
    proposePlan: vi.fn(),
    acceptPlan: vi.fn(),
    updatePlanTask: vi.fn(),
    getGoalProgress: vi.fn(),
    getGoalsProgress: vi.fn(),
    getBudgetConflicts: vi.fn(),
    parseExternalReport: vi.fn(),
    recordExternalReport: vi.fn(),
  }
})

import * as client from '@/lib/clients/goals'

// 时钟可注入：确认日期的文案不随真实日期漂移。
const FIXED_CLOCK = vi.hoisted(() => ({
  nowInstant: '2026-11-07T04:00:00.000Z',
  deviceTimeZone: 'Asia/Taipei',
  todayLocalDate: '2026-11-07',
}))
vi.mock('@/lib/local-date', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/local-date')>()
  return { ...actual, readClock: () => FIXED_CLOCK }
})

const listGoals = vi.mocked(client.listGoals)
const getGoal = vi.mocked(client.getGoal)
const getGoalProgress = vi.mocked(client.getGoalProgress)
const confirmGoalCompletion = vi.mocked(client.confirmGoalCompletion)
// 真实错误类（模块被 spread 保留了 actual）：页面按 code/status 分支，必须走真类。
const GoalApiError = client.GoalApiError

const RECONFIRM_AT = '2026-11-07T00:00:00+00:00'
const CONFIRMED_AT = '2026-11-07T02:00:00+00:00'

function confirmation(overrides: Partial<CompletionConfirmation> = {}): CompletionConfirmation {
  return { intentVersionId: null, confirmedAt: null, status: 'unknown', ...overrides }
}

function reconfirmRequired(): CompletionConfirmation {
  return confirmation({
    intentVersionId: 'intent-2',
    confirmedAt: RECONFIRM_AT,
    status: 'reconfirm_required',
  })
}

function confirmedNow(): CompletionConfirmation {
  return confirmation({
    intentVersionId: 'intent-3',
    confirmedAt: CONFIRMED_AT,
    status: 'confirmed',
  })
}

function summary(overrides: Partial<GoalSummary> = {}): GoalSummary {
  return {
    id: 'goal-1',
    createdAt: '2026-11-05T10:00:00+00:00',
    intentStatus: 'current',
    name: '写一个小工具',
    shortName: '工具',
    goalKind: 'open_learning',
    deadline: null,
    weeklyBudgetMinutes: null,
    intentVersionNo: 1,
    lifecycleStatus: 'completed',
    planRevisionNo: null,
    completionConfirmation: confirmation(),
    ...overrides,
  }
}

/**
 * 详情里的 `intent.versionNo` 刻意与列表投影的 `intentVersionNo` 不同（3 vs 1）：
 * 请求体里必须是**读到的 Detail 版本**，不是列表里的数字，也不是猜的。
 */
function detail(overrides: Partial<GoalDetail> = {}): GoalDetail {
  return {
    id: 'goal-1',
    createdAt: '2026-11-05T10:00:00+00:00',
    intentStatus: 'current',
    intent: {
      id: 'intent-3',
      goalId: 'goal-1',
      versionNo: 3,
      name: '写一个小工具',
      shortName: '工具',
      description: '',
      goalKind: 'open_learning',
      deadline: null,
      weeklyBudgetMinutes: null,
      completionCriteria: '能跑通',
      source: 'user',
      migrationVersion: null,
      createdAt: '2026-11-06T10:00:00+00:00',
    },
    intentVersions: [],
    lifecycleStatus: 'completed',
    lifecycleEvents: [],
    completionConfirmation: reconfirmRequired(),
    capabilities: [],
    phases: [],
    planRevisions: [],
    plan: null,
    strictModel: {
      goalVersionCount: 0,
      capabilityModel: 'not_established',
      intentBinding: 'not_bound',
    },
    ...overrides,
  }
}

function written(
  status: CompletionConfirmationWrite['status'],
  overrides: Partial<GoalDetail> = {},
): CompletionConfirmationWrite {
  return {
    status,
    confirmation: {
      id: 'goal_confirmation_abc',
      goalId: 'goal-1',
      confirmationNo: status === 'already_confirmed' ? 2 : 3,
      intentVersionId: 'intent-3',
      confirmedAt: CONFIRMED_AT,
      createdAt: CONFIRMED_AT,
    },
    goal: detail({ completionConfirmation: confirmedNow(), ...overrides }),
  }
}

function projection(): GoalProgress {
  return {
    projectionVersion: 'zhifan_goal_progress_projection_v1',
    readOnly: true,
    goal: {
      id: 'goal-1',
      intentStatus: 'current',
      intentVersionNo: 3,
      name: '写一个小工具',
      shortName: '工具',
      goalKind: 'open_learning',
      deadline: null,
      weeklyBudgetMinutes: null,
      lifecycleStatus: 'completed',
      capabilityNames: [],
      phaseNames: [],
    },
    progress: {
      activityCompletion: {
        kind: 'activity_completion',
        activities: 0,
        byStatus: {},
        byKind: {},
        activitiesWithDuration: 0,
        recordedMinutes: null,
        observations: 0,
        note: '活动与观察只说明发生过什么，不说明掌握。',
        combinedWithOthers: false,
      },
      taskCompletion: {
        kind: 'task_completion',
        planRevisionNo: null,
        tasks: 0,
        byStatus: {},
        note: '任务完成只表示任务做完；不改目标状态。',
        combinedWithOthers: false,
      },
      selfReport: {
        kind: 'self_report',
        records: 0,
        recentClaims: [],
        reportedPercentages: [],
        sourceType: 'user_report',
        verification: 'not_verified',
        note: '自报保留原话与自报属性；不计算掌握率。',
        combinedWithOthers: false,
      },
      evidenceConclusion: {
        kind: 'evidence_conclusion',
        status: 'not_established',
        objectiveProfiles: [],
        combinedPercentage: null,
        limitations: ['no_sealed_goal_version'],
        note: '尚无密封版本，证据不足。',
        combinedWithOthers: false,
      },
    },
    components: ['activity_completion', 'task_completion', 'self_report', 'evidence_conclusion'],
    combinedPercentage: null,
    limitations: ['components_are_not_additive'],
  }
}

function renderGoals() {
  return render(
    <MemoryRouter initialEntries={['/goals']}>
      <Routes>
        <Route path="/goals" element={<GoalsPage />} />
        <Route path="/goals/:goalId" element={<GoalsPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

function cardOf(goalId: string): HTMLElement {
  const card = document.querySelector(`[data-goal-id="${goalId}"]`)
  if (!(card instanceof HTMLElement)) throw new Error(`card ${goalId} not rendered`)
  return card
}

function noticeOf(goalId: string): HTMLElement {
  const notice = cardOf(goalId).querySelector('[data-completion-confirmation]')
  if (!(notice instanceof HTMLElement)) throw new Error(`notice ${goalId} not rendered`)
  return notice
}

function deferred<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((settle) => {
    resolve = settle
  })
  return { promise, resolve }
}

beforeEach(() => {
  vi.clearAllMocks()
  listGoals.mockResolvedValue({
    goals: [summary({ completionConfirmation: reconfirmRequired() })],
    total: 1,
  })
  getGoal.mockResolvedValue(detail())
  getGoalProgress.mockResolvedValue(projection())
})

describe('GoalsPage completion reconfirmation ①: only reconfirm_required has the action', () => {
  it('renders the button in reconfirm_required and no button (not even disabled) in the other two states', async () => {
    listGoals.mockResolvedValue({
      goals: [
        summary({ id: 'goal-reconfirm', completionConfirmation: reconfirmRequired() }),
        summary({
          id: 'goal-unknown',
          lifecycleStatus: 'active',
          completionConfirmation: confirmation(),
        }),
        summary({ id: 'goal-confirmed', completionConfirmation: confirmedNow() }),
      ],
      total: 3,
    })

    renderGoals()

    await waitFor(() => expect(noticeOf('goal-reconfirm')).toBeInTheDocument())

    const reconfirmButton = within(cardOf('goal-reconfirm')).getByRole('button', {
      name: '重新确认',
    })
    expect(reconfirmButton).toBeEnabled()
    expect(within(noticeOf('goal-reconfirm')).getAllByRole('button')).toHaveLength(1)
    expect(noticeOf('goal-reconfirm')).toHaveTextContent(/可以重新确认/)
    expect(noticeOf('goal-reconfirm')).not.toHaveTextContent(/尚未开放/)

    for (const other of ['goal-unknown', 'goal-confirmed']) {
      const notice = noticeOf(other)
      // 没有按钮，也没有“禁用态占位”。
      expect(notice.querySelectorAll('button')).toHaveLength(0)
      expect(within(cardOf(other)).queryByRole('button', { name: /确认/ })).not.toBeInTheDocument()
    }

    // 既有三态文案语义不变。
    expect(noticeOf('goal-unknown')).toHaveTextContent('尚未完成确认')
    expect(noticeOf('goal-unknown')).toHaveTextContent(/不回填、不推断/)
    expect(noticeOf('goal-confirmed')).toHaveTextContent(/确认日期/)
  })
})

describe('GoalsPage completion reconfirmation ②: GET version, then POST with it', () => {
  it('reads intent.versionNo from the Detail and sends exactly that as expectedIntentVersionNo', async () => {
    const user = userEvent.setup()
    const order: string[] = []
    getGoal.mockImplementation(async () => {
      order.push('GET /api/goals/goal-1')
      return detail()
    })
    confirmGoalCompletion.mockImplementation(async () => {
      order.push('POST /api/goals/goal-1/completion-confirmation')
      return written('applied')
    })

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() => expect(confirmGoalCompletion).toHaveBeenCalledTimes(1))
    expect(order).toEqual([
      'GET /api/goals/goal-1',
      'POST /api/goals/goal-1/completion-confirmation',
    ])
    // Detail 的 v3，不是列表投影里的 v1，也不是猜的；不传 confirmation_no（投影里没有）。
    expect(confirmGoalCompletion).toHaveBeenCalledWith('goal-1', {
      expectedIntentVersionNo: 3,
    })
  })
})

describe('GoalsPage completion reconfirmation ③: applied', () => {
  it('takes the response goal, shows confirmed with the local date, and reports success', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockResolvedValue(written('applied'))

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'confirmed'),
    )
    const expectedDate = readClock(new Date(CONFIRMED_AT)).todayLocalDate
    const confirmedOn = noticeOf('goal-1').querySelector('[data-confirmation-date]')
    expect(confirmedOn).toHaveAttribute('data-confirmation-date', expectedDate)
    expect(confirmedOn).toHaveTextContent(`确认日期 ${expectedDate}`)
    expect(screen.getByRole('status')).toHaveTextContent('完成条件已重新确认。')
    // 按钮随状态消失，不留在已确认的卡片上。
    expect(within(noticeOf('goal-1')).queryAllByRole('button')).toHaveLength(0)
  })
})

describe('GoalsPage completion reconfirmation ④: already_confirmed', () => {
  it('treats a replay as success, not as a failure', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockResolvedValue(written('already_confirmed'))

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'confirmed'),
    )
    expect(screen.getByRole('status')).toHaveTextContent('完成条件此前已确认')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(screen.queryByText(/失败/)).not.toBeInTheDocument()
  })
})

describe('GoalsPage completion reconfirmation ⑤: 409 conflict', () => {
  it('says the conditions were updated, stays unconverted, and refreshes the data', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockRejectedValue(
      new GoalApiError('完成条件已更新，请重新读取后再确认。', 'REVISION_CONFLICT', 409),
    )

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(
        '完成条件已被更新，请刷新后重试。',
      ),
    )
    // 仍是 reconfirm_required，不是已确认，也没有成功提示。
    expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(within(noticeOf('goal-1')).queryByText(/确认日期/)).not.toBeInTheDocument()
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
    // 刷新发生了：列表被重新读取（初次 + 冲突后）。
    await waitFor(() => expect(listGoals).toHaveBeenCalledTimes(2))
  })
})

describe('GoalsPage completion reconfirmation ⑥: 404 / 422 / network', () => {
  it('reports 404 as a missing goal, never as success', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockRejectedValue(
      new GoalApiError('目标不存在。', 'RESOURCE_NOT_FOUND', 404),
    )

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(
        /目标不存在.*可能已被删除/,
      ),
    )
    expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(screen.queryByText(/完成条件已重新确认/)).not.toBeInTheDocument()
  })

  it('shows the backend wording for 422', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockRejectedValue(
      new GoalApiError(
        '该目标没有完成条件版本，无法确认完成条件。',
        'INVALID_COMPLETION_CONFIRMATION',
        422,
      ),
    )

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(
        '该目标没有完成条件版本，无法确认完成条件。',
      ),
    )
    expect(screen.queryByRole('status')).not.toBeInTheDocument()
  })

  it('reports a network failure without claiming success', async () => {
    const user = userEvent.setup()
    confirmGoalCompletion.mockRejectedValue(new Error('无法连接本地后端服务，请确认 127.0.0.1:8010 已启动。'))

    renderGoals()
    await user.click(await screen.findByRole('button', { name: '重新确认' }))

    await waitFor(() =>
      expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(/重新确认失败/),
    )
    expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(screen.queryByText(/完成条件已重新确认|此前已确认/)).not.toBeInTheDocument()
  })
})

describe('GoalsPage completion reconfirmation ⑦: single flight', () => {
  it('sends exactly one request when the enabled button is clicked twice in one tick', async () => {
    // 真正证明 ref 单飞：两次点击发生在同一批更新里，第二次看到的按钮仍是
    // enabled（disabled 还没渲染出来），能挡住它的只有代码里的 in-flight 锁。
    const gate = deferred<GoalDetail>()
    getGoal.mockReturnValue(gate.promise)
    confirmGoalCompletion.mockResolvedValue(written('applied'))

    renderGoals()
    const button = await screen.findByRole('button', { name: '重新确认' })
    expect(button).toBeEnabled()

    act(() => {
      button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
      button.dispatchEvent(new MouseEvent('click', { bubbles: true }))
    })

    gate.resolve(detail())
    await waitFor(() =>
      expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'confirmed'),
    )
    expect(getGoal).toHaveBeenCalledTimes(1)
    expect(confirmGoalCompletion).toHaveBeenCalledTimes(1)
  })

  it('does not leave a clickable button that silently ignores clicks while a 409 refresh runs', async () => {
    // F5：409 之后重读期间按钮不能"看起来可点、点了没反应"。
    const list = deferred<{ goals: GoalSummary[]; total: number }>()
    const reconfirmList = {
      goals: [summary({ completionConfirmation: reconfirmRequired() })],
      total: 1,
    }
    listGoals.mockReturnValueOnce(Promise.resolve(reconfirmList))
    listGoals.mockReturnValueOnce(list.promise)
    confirmGoalCompletion.mockRejectedValue(
      new GoalApiError('完成条件已更新，请重新读取后再确认。', 'REVISION_CONFLICT', 409),
    )

    renderGoals()
    await userEvent.setup().click(await screen.findByRole('button', { name: '重新确认' }))
    await waitFor(() =>
      expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(
        '完成条件已被更新，请刷新后重试。',
      ),
    )

    // 重读还没回来：按钮处于进行中，点它不会再发请求。
    const pendingButton = within(noticeOf('goal-1')).getByRole('button')
    expect(pendingButton).toBeDisabled()
    fireEvent.click(pendingButton)
    expect(getGoal).toHaveBeenCalledTimes(1)

    list.resolve(reconfirmList)
    await waitFor(() => expect(within(noticeOf('goal-1')).getByRole('button')).toBeEnabled())
    // 刷新结束后错误仍在，且从头到尾没有第二个确认请求。
    expect(within(cardOf('goal-1')).getByRole('alert')).toHaveTextContent(
      '完成条件已被更新，请刷新后重试。',
    )
    expect(confirmGoalCompletion).toHaveBeenCalledTimes(1)
  })

  it('sends exactly one request even when the button is clicked again while pending', async () => {
    const user = userEvent.setup()
    const gate = deferred<GoalDetail>()
    getGoal.mockReturnValue(gate.promise)
    confirmGoalCompletion.mockResolvedValue(written('applied'))

    renderGoals()
    const button = await screen.findByRole('button', { name: '重新确认' })
    await user.click(button)

    const pendingButton = await screen.findByRole('button', { name: /正在重新确认/ })
    expect(pendingButton).toBeDisabled()
    fireEvent.click(pendingButton)
    fireEvent.click(pendingButton)

    gate.resolve(detail())

    await waitFor(() =>
      expect(noticeOf('goal-1')).toHaveAttribute('data-completion-confirmation', 'confirmed'),
    )
    expect(getGoal).toHaveBeenCalledTimes(1)
    expect(confirmGoalCompletion).toHaveBeenCalledTimes(1)
  })
})
