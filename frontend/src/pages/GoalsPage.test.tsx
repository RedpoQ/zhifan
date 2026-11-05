import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  BudgetConflictResult,
  ExternalReportParse,
  ExternalReportWrite,
  GoalDetail,
  GoalProgress,
  GoalSummary,
  PlanTask,
} from '@/lib/clients/goals'
import { GoalsPage } from './GoalsPage'

// The client is the only boundary mocked here: the page's own rules (minimal
// creation, equal-weight short name, task done != goal done) stay under test.
vi.mock('@/lib/clients/goals', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/clients/goals')>()
  return {
    ...actual,
    listGoals: vi.fn(),
    getGoal: vi.fn(),
    createGoal: vi.fn(),
    changeGoalLifecycle: vi.fn(),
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

const listGoals = vi.mocked(client.listGoals)
const getGoal = vi.mocked(client.getGoal)
const createGoal = vi.mocked(client.createGoal)
const changeGoalLifecycle = vi.mocked(client.changeGoalLifecycle)
const updatePlanTask = vi.mocked(client.updatePlanTask)
const getGoalProgress = vi.mocked(client.getGoalProgress)
const getBudgetConflicts = vi.mocked(client.getBudgetConflicts)
const parseExternalReport = vi.mocked(client.parseExternalReport)
const recordExternalReport = vi.mocked(client.recordExternalReport)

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
    lifecycleStatus: 'active',
    planRevisionNo: null,
    ...overrides,
  }
}

function task(overrides: Partial<PlanTask> = {}): PlanTask {
  return {
    id: 'task-1',
    planRevisionId: 'revision-1',
    goalId: 'goal-1',
    phaseId: null,
    capabilityId: null,
    title: '拆分需求',
    description: '',
    status: 'todo',
    sortOrder: 0,
    dueOn: null,
    estimatedMinutes: null,
    completedAt: null,
    createdAt: '2026-11-05T10:00:00+00:00',
    updatedAt: '2026-11-05T10:00:00+00:00',
    ...overrides,
  }
}

function detail(overrides: Partial<GoalDetail> = {}): GoalDetail {
  return {
    id: 'goal-1',
    createdAt: '2026-11-05T10:00:00+00:00',
    intentStatus: 'current',
    intent: {
      id: 'intent-1',
      goalId: 'goal-1',
      versionNo: 1,
      name: '写一个小工具',
      shortName: '工具',
      description: '',
      goalKind: 'open_learning',
      deadline: null,
      weeklyBudgetMinutes: null,
      completionCriteria: null,
      source: 'user',
      migrationVersion: null,
      createdAt: '2026-11-05T10:00:00+00:00',
    },
    intentVersions: [],
    lifecycleStatus: 'active',
    lifecycleEvents: [],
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

function projection(overrides: Partial<GoalProgress> = {}): GoalProgress {
  return {
    projectionVersion: 'zhifan_goal_progress_projection_v1',
    readOnly: true,
    goal: {
      id: 'goal-1',
      intentStatus: 'current',
      intentVersionNo: 1,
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
        activities: 1,
        byStatus: { planned: 0, active: 1, completed: 0, abandoned: 0 },
        byKind: { practice: 1 },
        activitiesWithDuration: 0,
        recordedMinutes: null,
        observations: 0,
        note: '活动与观察只说明发生过什么，不说明掌握。',
        combinedWithOthers: false,
      },
      taskCompletion: {
        kind: 'task_completion',
        planRevisionNo: 1,
        tasks: 2,
        byStatus: { done: 1, todo: 1 },
        note: '任务完成只表示任务做完；不改目标状态。',
        combinedWithOthers: false,
      },
      selfReport: {
        kind: 'self_report',
        records: 1,
        recentClaims: [
          {
            recordId: 'external-1',
            reportedAt: '2026-11-05T20:00:00+00:00',
            occurredOn: '2026-11-04',
            sourceType: 'user_report',
            verification: 'not_verified',
            accuracyPercent: 65,
            reportedPercentages: [65],
            durationMinutes: 30,
            topics: ['听力'],
            parserVersion: 'zhifan_external_report_parser_v1',
            masteryPercent: null,
          },
        ],
        reportedPercentages: [65],
        sourceType: 'user_report',
        verification: 'not_verified',
        note: '自报保留原话与自报属性；不计算掌握率。',
        combinedWithOthers: false,
      },
      evidenceConclusion: {
        kind: 'evidence_conclusion',
        status: 'not_established',
        goalVersionCount: 0,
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
    ...overrides,
  }
}

beforeEach(() => {
  vi.clearAllMocks()
  listGoals.mockResolvedValue({ goals: [], total: 0 })
  getGoalProgress.mockResolvedValue(projection())
})

describe('GoalsPage', () => {
  it('creates an open-learning goal from the minimum fields only', async () => {
    const user = userEvent.setup()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)

    render(<GoalsPage />)

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(screen.getByRole('button', { name: '保存目标' }))

    await waitFor(() =>
      expect(createGoal).toHaveBeenCalledWith({
        name: '写一个小工具',
        goalKind: 'open_learning',
        shortName: null,
        deadline: null,
        weeklyBudgetMinutes: null,
        completionCriteria: null,
      }),
    )
    expect((await screen.findAllByText(/尚未建立严格能力模型/)).length).toBeGreaterThan(0)
    expect(screen.getByRole('heading', { name: '写一个小工具' })).toBeInTheDocument()
  })

  it('marks a task done without claiming the goal is complete', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    const open = detail({
      plan: {
        id: 'revision-1',
        goalId: 'goal-1',
        revisionNo: 1,
        proposalRevisionId: 'proposal-1',
        title: '近期计划',
        summary: '',
        createdAt: '2026-11-05T10:00:00+00:00',
        acceptedAt: '2026-11-05T10:00:00+00:00',
        status: 'accepted',
        tasks: [task()],
      },
    })
    const finished = detail({
      plan: {
        ...open.plan!,
        tasks: [task({ status: 'done', completedAt: '2026-11-05T11:00:00+00:00' })],
      },
    })
    getGoal.mockResolvedValueOnce(open).mockResolvedValue(finished)
    updatePlanTask.mockResolvedValue({
      status: 'applied',
      task: finished.plan!.tasks[0],
      goal: {
        id: 'goal-1',
        lifecycleStatus: 'active',
        statusChanged: false,
        capabilityConcluded: false,
      },
    })

    render(<GoalsPage />)

    await user.click(await screen.findByRole('button', { name: '写一个小工具' }))
    await user.click(await screen.findByRole('button', { name: '完成' }))

    await waitFor(() =>
      expect(updatePlanTask).toHaveBeenCalledWith('goal-1', 'task-1', { status: 'done' }),
    )
    // The task says 已完成; the goal still says 进行中 and never says 目标已完成.
    await waitFor(() => expect(screen.getByText('已完成')).toBeInTheDocument())
    expect(screen.getAllByText('进行中').length).toBeGreaterThan(0)
    expect(screen.queryByText('目标已完成')).not.toBeInTheDocument()
    expect(screen.getByText(/完成任务不会改变目标状态/)).toBeInTheDocument()
  })

  it('pauses and resumes through explicit lifecycle actions', async () => {
    const user = userEvent.setup()
    listGoals
      .mockResolvedValueOnce({ goals: [summary()], total: 1 })
      .mockResolvedValue({
        goals: [summary({ lifecycleStatus: 'paused' })],
        total: 1,
      })
    changeGoalLifecycle.mockResolvedValue({ status: 'applied', goal: detail() })

    render(<GoalsPage />)

    await user.click(await screen.findByRole('button', { name: '暂停' }))

    await waitFor(() =>
      expect(changeGoalLifecycle).toHaveBeenCalledWith('goal-1', { status: 'paused' }),
    )
    expect(await screen.findByText('已暂停')).toBeInTheDocument()
  })
})

describe('GoalsPage progress and reporting (W5-06/W5-07)', () => {
  it('shows the four progress kinds separately and never a combined percentage', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())

    render(<GoalsPage />)

    await user.click(await screen.findByRole('button', { name: '写一个小工具' }))

    expect(await screen.findByText('学习进度（四类分开）')).toBeInTheDocument()
    expect(screen.getByText('不合并成百分比')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '活动完成' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '任务完成' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '自报' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: '证据结论' })).toBeInTheDocument()
    expect(screen.getByText('user_report')).toBeInTheDocument()
    expect(screen.getByText('未验证')).toBeInTheDocument()
    expect(screen.getByText(/自报百分比 65%/)).toBeInTheDocument()
    expect(screen.getAllByText(/尚未建立严格能力模型/).length).toBeGreaterThan(0)
    // No total and no percentage-of-progress is rendered anywhere.
    expect(screen.queryByText(/总进度/)).not.toBeInTheDocument()
    expect(screen.queryByText(/进度\s*\d+\s*%/)).not.toBeInTheDocument()
    expect(screen.getAllByText(/不计算掌握率|不合并为全局掌握率/).length).toBeGreaterThan(0)
  })

  it('reports budget conflicts with numbers and leaves deadlines alone', async () => {
    const user = userEvent.setup()
    const conflict: BudgetConflictResult = {
      projectionVersion: 'zhifan_goal_progress_projection_v1',
      readOnly: true,
      status: 'conflict',
      goals: [
        {
          goalId: 'goal-1',
          name: '两套听力',
          lifecycleStatus: 'active',
          deadline: '2026-03-01',
          weeklyBudgetMinutes: 90,
          intentVersionNo: 1,
        },
      ],
      budgetedGoals: [],
      unbudgetedGoals: [],
      committedWeeklyMinutes: 150,
      availableWeeklyMinutes: 120,
      headroomMinutes: -30,
      deadlinesUnchanged: true,
      note: '只给出冲突与建议，不修改任何预算或截止日期。',
      conflicts: [
        {
          code: 'weekly_budget_exceeds_available_time',
          committedMinutes: 150,
          availableMinutes: 120,
          overageMinutes: 30,
          detail: '2 个目标的周预算合计 150 分钟，超出每周可用 120 分钟，多出 30 分钟。',
          goalIds: ['goal-1'],
        },
      ],
      suggestions: [
        {
          code: 'reduce_weekly_budget',
          goalId: 'goal-1',
          message: '把「两套听力」的周预算从 90 分钟减到 72 分钟（减少 18 分钟）。',
          fromMinutes: 90,
          toMinutes: 72,
          reductionMinutes: 18,
          deadlineUnchanged: '2026-03-01',
        },
      ],
    }
    getBudgetConflicts.mockResolvedValue(conflict)

    render(<GoalsPage />)

    await user.type(screen.getByLabelText('每周可用时间（分钟）'), '120')
    await user.click(screen.getByRole('button', { name: '检查冲突' }))

    await waitFor(() => expect(getBudgetConflicts).toHaveBeenCalledWith(120))
    expect(await screen.findByText(/多出 30 分钟/)).toBeInTheDocument()
    expect(screen.getByText(/减到 72 分钟/)).toBeInTheDocument()
    expect(screen.getByText(/截止日期保持不变/)).toBeInTheDocument()
  })

  it('previews a deterministic parse and saves the learner words as a self report', async () => {
    const user = userEvent.setup()
    const parsed: ExternalReportParse = {
      parserVersion: 'zhifan_external_report_parser_v1',
      occurredOn: '2026-11-04',
      occurredOnSource: 'relative_date',
      durationMinutes: 30,
      durationParts: [{ minutes: 30, span: '30分钟' }],
      topics: ['听力'],
      quantities: [{ value: 2, unit: '套', span: '两套' }],
      accuracyPercent: 65,
      reportedPercentages: [65],
      reportedScores: [],
      unparsedText: '听力',
      assumptions: [],
      ambiguities: [],
      sourceType: 'user_report',
      verification: 'not_verified',
      capabilityClaim: null,
    }
    parseExternalReport.mockResolvedValue(parsed)
    const write: ExternalReportWrite = {
      status: 'applied',
      parse: parsed,
      activity: {
        id: 'activity-1',
        activityKind: 'external',
        goalIds: [],
        status: 'completed',
        resources: [],
      },
      record: {
        id: 'external-1',
        activityId: 'activity-1',
        rawText: '昨天两套听力各约 65%，练了30分钟',
        parsed: {},
        occurredOn: '2026-11-04',
        timezone: null,
        reportedAt: '2026-11-05T20:00:00+00:00',
        sourceType: 'user_report',
        dedupeKey: 'key-1',
        createdAt: '2026-11-05T20:00:00+00:00',
        verification: 'not_verified',
      },
      verification: 'not_verified',
      capabilityClaim: null,
    }
    recordExternalReport.mockResolvedValue(write)

    render(<GoalsPage />)

    const raw = '昨天两套听力各约 65%，练了30分钟'
    await user.type(screen.getByLabelText('外部学习原话'), raw)
    await user.click(screen.getByRole('button', { name: '解析预览' }))

    await waitFor(() => expect(parseExternalReport).toHaveBeenCalledWith({ rawText: raw }))
    expect(await screen.findByText('65%')).toBeInTheDocument()
    expect(screen.getByText('30 分钟')).toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '保存记录' }))

    await waitFor(() =>
      expect(recordExternalReport).toHaveBeenCalledWith(
        expect.objectContaining({ rawText: raw, activityId: null, durationMinutes: null }),
      ),
    )
    expect(await screen.findByRole('status')).toHaveTextContent('user_report')
    expect(screen.getByRole('status')).toHaveTextContent('not_verified')
  })
})
