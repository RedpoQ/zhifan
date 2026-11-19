import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  CompletionConfirmation,
  GoalDetail,
  GoalProgress,
  GoalSummary,
  GoalWrite,
} from '@/lib/clients/goals'
import { GoalsPage } from './GoalsPage'

/**
 * 完成条件「就地编辑」的接线（设计 B §8.2 / 差异 G-1）。
 *
 * 只 mock 客户端边界，页面的规则留下来受测：
 * - 落点是详情卡内原地展开的编辑态（不跳页、不弹窗），输入框预填当前版本的条件；
 * - 写只发 `completionCriteria` + 读到的 `expectedVersionNo`（不是列表投影里的数字）；
 * - 成功以响应里的 `goal` 为准，并在同一次交互里说明「新版本已追加、需重新确认」；
 * - 409 `REVISION_CONFLICT` 保留草稿 + 两个显式选择，绝不自动重试；
 * - 空条件不发送（没有清空接口，也不让重新确认失去对象）。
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
    updateGoalIntent: vi.fn(),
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
const updateGoalIntent = vi.mocked(client.updateGoalIntent)
// 真实错误类（模块被 spread 保留了 actual）：页面按 code/status 分支。
const GoalApiError = client.GoalApiError

function confirmation(overrides: Partial<CompletionConfirmation> = {}): CompletionConfirmation {
  return { intentVersionId: 'intent-3', confirmedAt: '2026-11-06T00:00:00+00:00', status: 'confirmed', ...overrides }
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
    intentVersionNo: 3,
    lifecycleStatus: 'active',
    planRevisionNo: null,
    completionConfirmation: confirmation(),
    ...overrides,
  }
}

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
    lifecycleStatus: 'active',
    lifecycleEvents: [],
    completionConfirmation: confirmation(),
    capabilities: [],
    phases: [],
    planRevisions: [],
    plan: null,
    strictModel: { goalVersionCount: 0, capabilityModel: 'not_established', intentBinding: 'not_bound' },
    ...overrides,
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
      lifecycleStatus: 'active',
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

function criteriaCard(): HTMLElement {
  return screen.getByTestId('goal-completion-criteria')
}

async function openEditor(): Promise<HTMLTextAreaElement> {
  const user = userEvent.setup()
  await screen.findByTestId('goal-completion-criteria')
  await user.click(within(criteriaCard()).getByRole('button', { name: '编辑' }))
  return (await screen.findByTestId('goal-completion-criteria-input')) as HTMLTextAreaElement
}

function renderGoals() {
  return render(
    <MemoryRouter initialEntries={['/goals/goal-1']}>
      <Routes>
        <Route path="/goals" element={<GoalsPage />} />
        <Route path="/goals/:goalId" element={<GoalsPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.clearAllMocks()
  listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
  getGoal.mockResolvedValue(detail())
  getGoalProgress.mockResolvedValue(projection())
})

describe('GoalsPage 完成条件就地编辑', () => {
  it('prefills the current criteria and writes only criteria + the detail version', async () => {
    const user = userEvent.setup()
    const next = '能独立写出稀疏矩阵的两种压缩存储，并说明各自的适用边界。'
    const written: GoalWrite = {
      status: 'applied',
      goal: detail({
        intent: { ...detail().intent!, versionNo: 4, completionCriteria: next },
        intentVersions: [],
        completionConfirmation: confirmation({
          intentVersionId: 'intent-4',
          confirmedAt: null,
          status: 'reconfirm_required',
        }),
      }),
    }
    updateGoalIntent.mockResolvedValue(written)
    getGoal.mockResolvedValue(detail())

    renderGoals()

    const textarea = await openEditor()
    expect(textarea.value).toBe('能跑通')

    await user.clear(textarea)
    await user.type(textarea, next)
    await user.click(within(criteriaCard()).getByRole('button', { name: '保存（追加新版本）' }))

    await waitFor(() => expect(updateGoalIntent).toHaveBeenCalledTimes(1))
    expect(updateGoalIntent.mock.calls[0][0]).toBe('goal-1')
    // 只发这两项：其它意图字段省略 = 保持当前值。
    expect(updateGoalIntent.mock.calls[0][1]).toEqual({
      completionCriteria: next,
      expectedVersionNo: 3,
    })

    // 以响应里的 goal 为准：新文本 + 新版本号 + 「需重新确认」同屏可见。
    await waitFor(() => expect(criteriaCard()).toHaveTextContent(next))
    expect(screen.queryByTestId('goal-completion-criteria-input')).not.toBeInTheDocument()
    expect(screen.getByTestId('goal-completion-criteria-notice')).toHaveTextContent('v4')
    expect(screen.getByTestId('goal-completion-criteria-notice')).toHaveTextContent(
      '需要重新确认',
    )
    expect(
      criteriaCard().querySelector('[data-completion-confirmation="reconfirm_required"]'),
    ).not.toBeNull()
  })

  it('refuses to send an empty criteria instead of clearing the confirmation target', async () => {
    const user = userEvent.setup()
    renderGoals()

    const textarea = await openEditor()
    await user.clear(textarea)
    await user.click(within(criteriaCard()).getByRole('button', { name: '保存（追加新版本）' }))

    const error = await screen.findByTestId('goal-completion-criteria-error')
    expect(error).toHaveAttribute('role', 'alert')
    expect(error).toHaveTextContent('不能留空')
    expect(updateGoalIntent).not.toHaveBeenCalled()
    expect(screen.getByTestId('goal-completion-criteria-input')).toHaveValue('')
  })

  it('keeps the draft on 409 and retries only after a real re-read of the latest version', async () => {
    const user = userEvent.setup()
    const draft = '我自己写的完成条件。'
    updateGoalIntent.mockRejectedValueOnce(
      new GoalApiError('目标意图已更新，请重新读取后再修改。', 'REVISION_CONFLICT', 409),
    )
    getGoal
      .mockResolvedValueOnce(detail())
      .mockResolvedValueOnce(
        detail({ intent: { ...detail().intent!, versionNo: 5, completionCriteria: '别处写的条件' } }),
      )
    updateGoalIntent.mockResolvedValueOnce({
      status: 'applied',
      goal: detail({
        intent: { ...detail().intent!, versionNo: 6, completionCriteria: draft },
        completionConfirmation: confirmation({
          intentVersionId: 'intent-6',
          confirmedAt: null,
          status: 'reconfirm_required',
        }),
      }),
    })

    renderGoals()

    const textarea = await openEditor()
    await user.clear(textarea)
    await user.type(textarea, draft)
    await user.click(within(criteriaCard()).getByRole('button', { name: '保存（追加新版本）' }))

    const error = await screen.findByTestId('goal-completion-criteria-error')
    expect(error).toHaveAttribute('role', 'alert')
    expect(error).toHaveTextContent('已在别处更新')
    // 草稿保留，不静默覆盖。
    expect(screen.getByTestId('goal-completion-criteria-input')).toHaveValue(draft)
    // 两个显式选择：读取最新版本 / 保留我的修改重试（不自动重试）。
    expect(within(criteriaCard()).getByRole('button', { name: '读取最新版本' })).toBeEnabled()
    const retry = within(criteriaCard()).getByRole('button', { name: '保留我的修改重试' })
    expect(retry).toBeEnabled()
    // 旧版本号重发只会再 409 一次：保存按钮在冲突态不出现，只剩两个显式选择。
    expect(
      within(criteriaCard()).queryByRole('button', { name: '保存（追加新版本）' }),
    ).not.toBeInTheDocument()
    expect(updateGoalIntent).toHaveBeenCalledTimes(1)

    await user.click(retry)

    await waitFor(() => expect(updateGoalIntent).toHaveBeenCalledTimes(2))
    // 重试前真的重读了详情：用的是新版本 5，不是失败的 3。
    expect(updateGoalIntent.mock.calls[1][1]).toEqual({
      completionCriteria: draft,
      expectedVersionNo: 5,
    })
    await waitFor(() =>
      expect(screen.getByTestId('goal-completion-criteria-notice')).toHaveTextContent('v6'),
    )
    expect(screen.queryByTestId('goal-completion-criteria-input')).not.toBeInTheDocument()
  })

  it('replaces the draft with the latest version when the learner chooses to read it', async () => {
    const user = userEvent.setup()
    const draft = '我的草稿。'
    updateGoalIntent.mockRejectedValueOnce(
      new GoalApiError('目标意图已更新，请重新读取后再修改。', 'REVISION_CONFLICT', 409),
    )
    getGoal
      .mockResolvedValueOnce(detail())
      .mockResolvedValueOnce(
        detail({ intent: { ...detail().intent!, versionNo: 5, completionCriteria: '别处写的条件' } }),
      )

    renderGoals()

    const textarea = await openEditor()
    await user.clear(textarea)
    await user.type(textarea, draft)
    await user.click(within(criteriaCard()).getByRole('button', { name: '保存（追加新版本）' }))
    await screen.findByTestId('goal-completion-criteria-error')

    await user.click(within(criteriaCard()).getByRole('button', { name: '读取最新版本' }))

    await waitFor(() =>
      expect(screen.getByTestId('goal-completion-criteria-input')).toHaveValue('别处写的条件'),
    )
    expect(within(criteriaCard()).queryByRole('button', { name: '保留我的修改重试' })).not.toBeInTheDocument()
    expect(screen.getByTestId('goal-completion-criteria-notice')).toHaveTextContent('v5')
    // 读取不会写入：只有那一次失败的保存。
    expect(updateGoalIntent).toHaveBeenCalledTimes(1)
  })
})
