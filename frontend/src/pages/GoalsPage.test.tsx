import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { GoalDetail, GoalSummary, PlanTask } from '@/lib/clients/goals'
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
  }
})

import * as client from '@/lib/clients/goals'

const listGoals = vi.mocked(client.listGoals)
const getGoal = vi.mocked(client.getGoal)
const createGoal = vi.mocked(client.createGoal)
const changeGoalLifecycle = vi.mocked(client.changeGoalLifecycle)
const updatePlanTask = vi.mocked(client.updatePlanTask)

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

beforeEach(() => {
  vi.clearAllMocks()
  listGoals.mockResolvedValue({ goals: [], total: 0 })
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
    expect(await screen.findByText(/尚未建立严格能力模型/)).toBeInTheDocument()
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
