import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  BudgetConflictResult,
  EvidenceCandidate,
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
    listEvidenceCandidates: vi.fn(),
    linkGoalEvidence: vi.fn(),
  }
})

import * as client from '@/lib/clients/goals'

// 时钟可以注入：固定“今天”，否则截止文案会随真实日期漂移。
const FIXED_CLOCK = vi.hoisted(() => ({
  nowInstant: '2026-11-07T04:00:00.000Z',
  deviceTimeZone: 'Asia/Taipei',
  todayLocalDate: '2026-11-07',
}))
vi.mock('@/lib/local-date', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/local-date')>()
  return { ...actual, readClock: () => FIXED_CLOCK }
})

function LocationProbe() {
  return <p data-testid="location">{useLocation().pathname}</p>
}

/** 真实路由形状：`/goals` 与 `/goals/:goalId` 是同一页面的两个路径。 */
// 断言用的 fixture 名：目标名字来自测试自己的 summary()，不重复写死。
// `GoalSummary.name` 允许为 null；这里断言的是 fixture 里那个具体的名字。
const goalName = summary().name as string
const secondGoalName = '第二个目标'
const thirdGoalName = '第三个目标'

/** 进度面板：`data-progress-status` 由页面已有状态派生。 */
function progressPanel(): HTMLElement {
  const panel = globalThis.document.querySelector<HTMLElement>('[data-progress-combined]')
  expect(panel).not.toBeNull()
  return panel as HTMLElement
}

function renderGoals(initialEntry = '/goals') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <LocationProbe />
      <Routes>
        <Route path="/goals" element={<GoalsPage />} />
        <Route path="/goals/:goalId" element={<GoalsPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

const listGoals = vi.mocked(client.listGoals)
const getGoal = vi.mocked(client.getGoal)
const createGoal = vi.mocked(client.createGoal)
const createGoalCapability = vi.mocked(client.createGoalCapability)
const proposePlan = vi.mocked(client.proposePlan)
const changeGoalLifecycle = vi.mocked(client.changeGoalLifecycle)
const updatePlanTask = vi.mocked(client.updatePlanTask)
const getGoalProgress = vi.mocked(client.getGoalProgress)
const getBudgetConflicts = vi.mocked(client.getBudgetConflicts)
const listEvidenceCandidates = vi.mocked(client.listEvidenceCandidates)
const linkGoalEvidence = vi.mocked(client.linkGoalEvidence)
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
    completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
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
    completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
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
  it('does not stack its own page padding and width cap on top of the shell', async () => {
    renderGoals()
    await screen.findByRole('heading', { level: 1, name: '目标与计划' })

    // 外壳已经提供 px-4 lg:px-6 xl:px-8；页面再写 p-6 + max-w-5xl 就是双内边距。
    const heading = await screen.findByRole('heading', { level: 1, name: '目标与计划' })
    const root = heading.closest('section')
    expect(root).not.toBeNull()
    expect(root).not.toHaveClass('p-6')
    expect(root!.className).not.toMatch(/max-w-5xl/)
    expect(root!.className).not.toMatch(/(^|\s)mx-auto(\s|$)/)
  })

  it('submits one goal for two same-tick saves', async () => {
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    renderGoals()
    fireEvent.change(await screen.findByLabelText('名称'), { target: { value: '写一个小工具' } })
    // 「保存目标」是 type=button（不在 form 里），所以同 tick 双提交只能靠点击。
    const save = screen.getByRole('button', { name: '保存目标' })
    act(() => {
      fireEvent.click(save)
      fireEvent.click(save)
    })

    await screen.findByRole('heading', { name: goalName })
    expect(createGoal).toHaveBeenCalledTimes(1)
    expect(createGoal.mock.calls[0][0].goalId).toBeTruthy()
  })

  it('creates an open-learning goal from the minimum fields only', async () => {
    const user = userEvent.setup()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)

    renderGoals()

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
        goalId: expect.any(String),
      }),
    )
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-evidence-status]')).toHaveAttribute(
        'data-evidence-status',
        'not_established',
      ),
    )
    expect(globalThis.document.querySelector('[data-evidence-status]')).toHaveAttribute(
      'data-evidence-status',
      'not_established',
    )
    expect(screen.getByRole('heading', { name: goalName })).toBeInTheDocument()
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

    renderGoals()

    await user.click(await screen.findByRole('button', { name: goalName }))
    await user.click(await screen.findByRole('button', { name: '完成' }))

    await waitFor(() =>
      expect(updatePlanTask).toHaveBeenCalledWith('goal-1', 'task-1', { status: 'done' }),
    )
    // The task says 已完成; the goal still says 进行中 and never says 目标已完成.
    const planSection = (await screen.findByRole('heading', { name: '当前计划' })).closest('section')
    await waitFor(() => expect(planSection).toHaveTextContent(/已完成/))
    expect(document.querySelector('[data-goal-id="goal-1"]')).toHaveTextContent('进行中')
    expect(globalThis.document.querySelector('[data-goal-lifecycle-status]')).toHaveAttribute(
      'data-goal-lifecycle-status',
      'active',
    )
    expect(planSection).toHaveTextContent(/完成任务不会改变目标状态/)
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

    renderGoals()

    await user.click(await screen.findByRole('button', { name: '暂停' }))

    await waitFor(() =>
      expect(changeGoalLifecycle).toHaveBeenCalledWith('goal-1', { status: 'paused' }),
    )
    await waitFor(() =>
      expect(document.querySelector('[data-goal-id="goal-1"]')).toHaveTextContent('已暂停'),
    )
  })
})

describe('GoalsPage progress and reporting (W5-06/W5-07)', () => {
  it('shows the four progress kinds separately and never a combined percentage', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())

    renderGoals()

    await user.click(await screen.findByRole('button', { name: goalName }))

    // 进度面板的状态与四类分区都由页面已有状态派生，断言不再依赖面板文案。
    await waitFor(() => expect(progressPanel()).toHaveAttribute('data-progress-status', 'ready'))
    const panel = progressPanel()
    expect(panel).toHaveAttribute('data-progress-combined', 'none')
    for (const section of ['activity', 'task', 'self_report', 'evidence']) {
      expect(panel.querySelector(`[data-progress-section="${section}"]`)).not.toBeNull()
    }
    expect(panel).toHaveAttribute('data-self-report-source', 'user_report')
    expect(panel).toHaveAttribute('data-self-report-verification', 'not_verified')
    expect(panel).toHaveAttribute('data-self-report-percentages', '65')
    expect(panel).toHaveAttribute('data-evidence-status', 'not_established')
    // 反向断言：不得出现总进度或百分比进度。
    expect(screen.queryByText(/总进度/)).not.toBeInTheDocument()
    expect(screen.queryByText(/进度\s*\d+\s*%/)).not.toBeInTheDocument()
    expect(panel.querySelectorAll('[data-progress-section]')).toHaveLength(4)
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

    renderGoals()

    await user.type(screen.getByLabelText('每周可用时间（分钟）'), '120')
    await user.click(screen.getByRole('button', { name: '检查冲突' }))

    await waitFor(() => expect(getBudgetConflicts).toHaveBeenCalledWith(120))
    const budgetPanel = await screen.findByRole('region', { name: '周预算与多目标冲突' })
    expect(budgetPanel).toHaveTextContent(/多出 30 分钟/)
    expect(budgetPanel).toHaveTextContent(/减到 72 分钟/)
    expect(budgetPanel).toHaveTextContent(/截止日期保持不变/)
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

    renderGoals()

    const raw = '昨天两套听力各约 65%，练了30分钟'
    await user.type(screen.getByLabelText('外部学习原话'), raw)
    await user.click(screen.getByRole('button', { name: '解析预览' }))

    await waitFor(() => expect(parseExternalReport).toHaveBeenCalledWith({ rawText: raw }))
    // 解析预览是 aria-label="解析结果" 的 dl：按区域读属性化后的数据。
    await waitFor(() =>
      expect(globalThis.document.querySelector('[data-parse-table-status]')).not.toBeNull(),
    )
    const parsedPreview = globalThis.document.querySelector('[data-parse-table-status]')
    expect(parsedPreview).toHaveTextContent('65%')
    expect(parsedPreview).toHaveTextContent('30 分钟')

    await user.click(screen.getByRole('button', { name: '保存记录' }))

    await waitFor(() =>
      expect(recordExternalReport).toHaveBeenCalledWith(
        expect.objectContaining({ rawText: raw, activityId: null, durationMinutes: null }),
      ),
    )
    const status = await screen.findByRole('status')
    expect(status).toHaveAttribute('data-source-type', 'user_report')
    expect(status).toHaveAttribute('data-verification', 'not_verified')
    expect(status).toHaveTextContent('本人自报')
    expect(status).toHaveTextContent('未核验（不算掌握证明）')
    expect(status).not.toHaveTextContent('user_report')
    expect(status).not.toHaveTextContent('not_verified')
  })
})

function detailNamed(id: string, name: string, shortName: string | null = null) {
  const base = detail()
  return detail({
    id,
    intent: { ...base.intent!, id: `intent-${id}`, goalId: id, name, shortName },
    intentVersions: [{ ...base.intent!, id: `intent-${id}`, goalId: id, name, shortName }],
  })
}

describe('GoalsPage goal detail deep link (C2-GOALDETAIL-01)', () => {
  it('opens /goals/:goalId directly and shows the same goal after a reload', async () => {
    listGoals.mockResolvedValue({
      goals: [summary(), summary({ id: 'goal-2', name: '第二个目标', shortName: '第二' })],
      total: 2,
    })
    getGoal.mockImplementation(async (goalId: string) =>
      goalId === 'goal-2'
        ? detailNamed('goal-2', '第二个目标', '第二')
        : detailNamed('goal-1', '写一个小工具', '工具'),
    )

    const first = renderGoals('/goals/goal-2')

    expect(await screen.findByRole('heading', { name: secondGoalName })).toBeInTheDocument()
    // 身份来自 URL：读的就是 URL 里那个 id，不是数组第一项。
    expect(getGoal).toHaveBeenCalledWith('goal-2')
    expect(screen.queryByRole('heading', { name: goalName })).not.toBeInTheDocument()

    // 刷新同一个 URL：还是同一个对象。
    first.unmount()
    renderGoals('/goals/goal-2')

    expect(await screen.findByRole('heading', { name: secondGoalName })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-2')
  })

  it('shows the deadline through the shared local-date entry', async () => {
    listGoals.mockResolvedValue({ goals: [summary({ deadline: '2026-11-30' })], total: 1 })
    getGoal.mockResolvedValue(
      detail({ intent: { ...detail().intent!, deadline: '2026-11-30' } }),
    )

    renderGoals('/goals/goal-1')

    // 固定时钟 2026-11-07 → 2026-11-30 是 23 个日历日。
    const detailPanel = await screen.findByRole('region', { name: goalName })
    const detailDeadline = detailPanel.querySelector('[data-deadline-status]')
    expect(detailDeadline).toHaveAttribute('data-deadline-status', 'remaining')
    expect(detailDeadline).toHaveTextContent('截止 2026-11-30（还剩 23 天）')

    const listRow = document.querySelector('[data-goal-id="goal-1"]')
    expect(listRow).not.toBeNull()
    expect(listRow!.querySelector('[data-deadline-status]')).toHaveAttribute(
      'data-deadline-status',
      'remaining',
    )
    expect(listRow).toHaveTextContent('2026-11-30（还剩 23 天）')
  })

  it('returns to the full list without refetching or resetting it', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({
      goals: [
        summary(),
        summary({ id: 'goal-2', name: '第二个目标', shortName: '第二' }),
        summary({ id: 'goal-3', name: '第三个目标', shortName: '第三' }),
      ],
      total: 3,
    })
    getGoal.mockResolvedValue(detailNamed('goal-1', '写一个小工具', '工具'))

    renderGoals()

    await user.click(await screen.findByRole('button', { name: goalName }))
    expect(await screen.findByRole('heading', { name: goalName })).toBeInTheDocument()
    expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1')
    expect(listGoals).toHaveBeenCalledTimes(1)

    await user.click(screen.getByRole('link', { name: '返回目标列表' }))

    // 列表：全部目标都还在，没有兜底重置；来源卡片仍是当前项。
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
    expect(screen.getByRole('button', { name: secondGoalName })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: thirdGoalName })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: goalName })).toHaveAttribute(
      'aria-current',
      'true',
    )
    expect(screen.queryByRole('heading', { name: goalName })).not.toBeInTheDocument()
    // 列表没有被重新拉取（不会因此把滚动/选中打乱）。
    expect(listGoals).toHaveBeenCalledTimes(1)
  })

  it('stays on the page and offers a way back when the goal cannot be read', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockRejectedValue(new Error('目标不存在'))

    renderGoals('/goals/missing-goal')

    expect(await screen.findByRole('alert')).toHaveTextContent('目标不存在')
    expect(globalThis.document.querySelector('[data-goal-detail-error-status]')).toHaveAttribute(
      'data-goal-detail-error-status',
      'detail_unreadable',
    )
    expect(globalThis.document.querySelectorAll('a[href="/goals"]')[0]).toHaveAttribute(
      'href',
      '/goals',
    )
    // 不静默跳到别的目标，也不把列表换成空成功态。
    expect(screen.queryByRole('heading', { name: goalName })).not.toBeInTheDocument()
    expect(globalThis.document.querySelector('[data-goals-status="empty"]')).toBeNull()
    expect(screen.getByRole('button', { name: goalName })).toBeInTheDocument()

    await user.click(screen.getAllByRole('link', { name: '返回目标列表' })[0])
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('keeps the typed input when creating a goal fails', async () => {
    const user = userEvent.setup()
    createGoal.mockRejectedValue(new Error('保存失败'))

    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.type(screen.getByLabelText('简称（可选，等权展示）'), '工具')
    await user.type(screen.getByLabelText('截止日期（可选，YYYY-MM-DD）'), '2026-11-30')
    await user.click(screen.getByRole('button', { name: '保存目标' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
    expect(screen.getByLabelText('简称（可选，等权展示）')).toHaveValue('工具')
    expect(screen.getByLabelText('截止日期（可选，YYYY-MM-DD）')).toHaveValue('2026-11-30')
    // 失败不跳到详情，URL 保持列表。
    expect(getGoal).not.toHaveBeenCalled()
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
  })

  it('keeps the typed input when a detail edit fails', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())
    createGoalCapability.mockRejectedValue(new Error('能力维度保存失败'))
    proposePlan.mockRejectedValue(new Error('计划建议保存失败'))

    renderGoals('/goals/goal-1')

    await user.type(await screen.findByLabelText('能力维度名称'), '听力')
    await user.click(screen.getByRole('button', { name: '添加能力维度' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('能力维度保存失败')
    // 失败不清空输入，也不离开详情 URL。
    expect(screen.getByLabelText('能力维度名称')).toHaveValue('听力')
    expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1')

    await user.type(screen.getByLabelText('计划建议标题'), '近期计划')
    await user.type(screen.getByLabelText('任务（每行一个）'), '拆分需求')
    await user.click(screen.getByRole('button', { name: '保存计划建议' }))

    expect(await screen.findByRole('alert')).toHaveTextContent('计划建议保存失败')
    expect(screen.getByLabelText('计划建议标题')).toHaveValue('近期计划')
    expect(screen.getByLabelText('任务（每行一个）')).toHaveValue('拆分需求')
  })
})

// ---------------------------------------------------------------------------
// B1：目标页信息架构。目标内容 / 可观察进度（只许真实计数）/ 下一步行动 /
// 完成条件必须在同一个视野里，完成后状态变化要看得见。
// ---------------------------------------------------------------------------
describe('GoalsPage information architecture', () => {
  function acceptedPlan(tasks: PlanTask[]) {
    return {
      id: 'revision-1',
      goalId: 'goal-1',
      revisionNo: 1,
      proposalRevisionId: null,
      title: '近期计划',
      summary: '',
      createdAt: '2026-11-05T10:00:00+00:00',
      acceptedAt: '2026-11-05T10:00:00+00:00',
      status: 'accepted' as const,
      tasks,
    }
  }

  it('shows goal content, completion criteria, real counts and the next action together', async () => {
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(
      detail({
        intent: { ...detail().intent!, completionCriteria: '能独立手写二分查找' },
        plan: acceptedPlan([
          task({ id: 'task-1', title: '拆分需求', status: 'done' }),
          task({ id: 'task-2', title: '写测试', status: 'todo' }),
        ]),
      }),
    )

    renderGoals('/goals/goal-1')

    const summaryBlock = await screen.findByTestId('goal-detail-summary')
    expect(within(summaryBlock).getByRole('heading', { name: '目标内容' })).toBeInTheDocument()

    // 完成条件：来自真实的 intent 字段，不是编的。
    expect(screen.getByTestId('goal-completion-criteria')).toHaveTextContent('能独立手写二分查找')

    // 可观察进度：只允许真实计数（完成 1/2），不允许虚构百分比。
    const progressBlock = screen.getByTestId('goal-progress-summary')
    expect(progressBlock).toHaveTextContent('完成 1/2')
    expect(progressBlock.textContent ?? '').not.toContain('%')

    // 下一步行动：来自真实的待办任务标题。
    expect(screen.getByTestId('goal-next-actions')).toHaveTextContent('写测试')
  })

  it('says the completion criteria are not set instead of leaving a blank line', async () => {
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())

    renderGoals('/goals/goal-1')

    expect(await screen.findByTestId('goal-completion-criteria')).toHaveTextContent(
      '尚未设置完成标准',
    )
  })

  it('does not turn a failed progress read into zeros', async () => {
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())
    getGoalProgress.mockRejectedValue(new Error('进度接口不可用'))

    renderGoals('/goals/goal-1')

    const progressBlock = await screen.findByTestId('goal-progress-summary')
    expect(progressBlock).toHaveTextContent('还没有读回来')
    expect(progressBlock.textContent ?? '').not.toContain('完成 0/')
  })

  it('makes a finished goal visible: status badge and a written notice after the change', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal
      .mockResolvedValueOnce(detail())
      .mockResolvedValue(detail({ lifecycleStatus: 'completed' }))
    changeGoalLifecycle.mockResolvedValue({
      status: 'applied',
      goal: detail({ lifecycleStatus: 'completed' }),
    })

    renderGoals('/goals/goal-1')

    expect(await screen.findByTestId('goal-detail-status')).toHaveTextContent('进行中')
    await user.click(await screen.findByRole('button', { name: '标记完成' }))

    await waitFor(() =>
      expect(screen.getByTestId('goal-detail-status')).toHaveTextContent('目标已完成'),
    )
    expect(screen.getByTestId('goal-lifecycle-notice')).toHaveTextContent(
      '目标状态已更新为「目标已完成」',
    )
  })
})

// ---------------------------------------------------------------------------
// I3（审查第 2 轮提示）：目标列表页的生命周期写入公告与错误能否同屏。
// 构造「先成功、后失败」的真实顺序：如果旧公告还挂着，读者会把上一次的成功
// 当成本次失败的结果 —— 那就必须改成「只留最新的结果」。
// ---------------------------------------------------------------------------
describe('GoalsPage lifecycle feedback ordering', () => {
  it('never shows a stale lifecycle success banner next to a newer write failure', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    changeGoalLifecycle
      .mockResolvedValueOnce({
        status: 'applied',
        goal: detail({ lifecycleStatus: 'completed' }),
      })
      .mockRejectedValueOnce(new Error('目标写入失败'))

    renderGoals()

    // 第一次生命周期写入成功：公告出现。
    await user.click(await screen.findByRole('button', { name: '标记完成' }))
    expect(await screen.findByTestId('goal-lifecycle-notice')).toHaveTextContent(
      '目标状态已更新为「目标已完成」',
    )

    // 同一目标的下一次写入失败：屏幕上只能留最新的结果（错误）。
    await user.click(screen.getByRole('button', { name: '暂停' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('目标写入失败')
    expect(screen.queryByTestId('goal-lifecycle-notice')).not.toBeInTheDocument()
  })
})

// ---------------------------------------------------------------------------
// #392：目标证据栏按显式绑定的能力版本读回支持、反例与覆盖。
// 无绑定说“证据不足”，不把“还没关联”写成“能力为零”。
// ---------------------------------------------------------------------------
describe('GoalsPage evidence column', () => {
  function linkedProjection(): GoalProgress {
    const base = projection()
    return {
      ...base,
      progress: {
        ...base.progress,
        evidenceConclusion: {
          kind: 'evidence_conclusion',
          status: 'sealed_model_present',
          goalVersionId: 'goal_version_1',
          goalVersionNo: 1,
          goalVersionCount: 1,
          objectiveProfiles: [
            {
              objectiveId: 'objective_1',
              objectiveVersionId: 'objective_version_1',
              status: 'bounded_profile',
              supported: true,
              contested: false,
              coverageStatus: 'observed',
              supportingCount: 1,
              counterCount: 0,
              supportingAttemptIds: ['attempt-1'],
              counterAttemptIds: [],
              limitations: ['criterion_text_contract_observation_only'],
              masteryPercent: null,
            },
          ],
          combinedPercentage: null,
          limitations: ['bounded_per_objective_version', 'not_a_global_mastery_rate'],
          note: '逐 ObjectiveVersion 的有界结论；不合并为全局掌握率。',
          combinedWithOthers: false,
        },
      },
    }
  }

  it('显示绑定的目标版本与其能力版本，并说明支持数、反例与覆盖', async () => {
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail({ strictModel: {
      goalVersionCount: 1,
      capabilityModel: 'sealed_versions_present',
      intentBinding: 'not_bound',
    } }))
    getGoalProgress.mockResolvedValue(linkedProjection())

    renderGoals('/goals/goal-1')

    const panel = await screen.findByTestId('goal-evidence-panel')
    expect(panel).toHaveAttribute('data-evidence-status', 'sealed_model_present')
    expect(panel).toHaveAttribute('data-evidence-goal-version-id', 'goal_version_1')
    expect(panel).toHaveAttribute('data-evidence-goal-version-no', '1')
    expect(within(panel).getByText(/已关联第 1 版目标的练习记录（共 1 项）/)).toBeInTheDocument()
    expect(panel.querySelector('[data-objective-version-id="objective_version_1"]')).not.toBeNull()
    expect(within(panel).getByText(/第 1 项练习：有 1 条支持证据 · 无反例 · 覆盖 已观察/)).toBeInTheDocument()
    expect(panel).not.toHaveTextContent('objective_version_1')
    expect(panel).not.toHaveTextContent('observed')
    expect(panel).not.toHaveTextContent('%')
  })

  it('无绑定时说证据不足，并能显式关联一个已有可核验版本', async () => {
    const user = userEvent.setup()
    listGoals.mockResolvedValue({ goals: [summary()], total: 1 })
    getGoal.mockResolvedValue(detail())
    listEvidenceCandidates.mockResolvedValue({
      readOnly: true,
      candidates: [
        {
          objectiveVersionId: 'objective_version_1',
          objectiveId: 'objective_1',
          versionNo: 1,
          actionText: '回忆并写出',
          contentText: '资料中的定义',
          documentIds: ['doc-1'],
          documentTitles: ['提取练习.md'],
          learningUnitCount: 1,
          freshness: 'current',
          linkable: true,
          claimProfile: {
            status: 'bounded_profile',
            supported: true,
            contested: false,
            coverageStatus: 'observed',
            supportingCount: 1,
            counterCount: 0,
            limitations: [],
            masteryPercent: null,
          },
        },
      ] satisfies EvidenceCandidate[],
      total: 1,
      limit: 50,
      limitations: [],
      note: '',
    })
    linkGoalEvidence.mockResolvedValue({
      status: 'applied',
      goalVersion: {
        id: 'goal_version_1',
        goalId: 'goal-1',
        versionNo: 1,
        outcomeText: '写一个小工具',
        mode: 'mastery',
        deadline: null,
        scopeJson: '{"documentIds":["doc-1"]}',
        sealedAt: '2026-11-07T04:00:00+00:00',
        objectiveBindings: [],
      },
      goal: detail(),
    })

    renderGoals('/goals/goal-1')

    const panel = await screen.findByTestId('goal-evidence-panel')
    expect(within(panel).getByText(/证据不足，不等于能力为零/)).toBeInTheDocument()

    await user.click(within(panel).getByRole('button', { name: '选择已有练习记录' }))
    await user.click(await within(panel).findByRole('checkbox', { name: /回忆并写出/ }))
    await user.click(within(panel).getByRole('button', { name: /关联所选记录/ }))

    await waitFor(() =>
      expect(linkGoalEvidence).toHaveBeenCalledWith('goal-1', {
        objectiveVersionIds: ['objective_version_1'],
        documentIds: ['doc-1'],
      }),
    )
    // 关联成功后重新读取详情与进度：证据栏以下一次投影为准。
    await waitFor(() => expect(getGoalProgress).toHaveBeenCalledTimes(2))
  })
})
