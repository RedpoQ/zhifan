import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, describe, expect, it, vi } from 'vitest'

import type {
  EvidenceCandidate,
  EvidenceCandidateList,
  EvidenceLinkWrite,
  GoalDetail,
  GoalProgress,
} from '@/lib/clients/goals'
import { GoalsPage } from './GoalsPage'

/**
 * 「新建目标」一次提交意图的闭环（T1-GOALFORM-01 A1–A7）。
 *
 * 这里只 mock 客户端边界；页面自己的规则留下来受测：
 * 取消不写库、失败不丢输入、原样重试复用同一 request id、改过字段就是新意图。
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
    listEvidenceCandidates: vi.fn(),
    linkGoalEvidence: vi.fn(),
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
const createGoal = vi.mocked(client.createGoal)
const getGoalProgress = vi.mocked(client.getGoalProgress)
const listEvidenceCandidates = vi.mocked(client.listEvidenceCandidates)
const linkGoalEvidence = vi.mocked(client.linkGoalEvidence)

function LocationProbe() {
  return <p data-testid="location">{useLocation().pathname}</p>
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
      shortName: null,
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
    completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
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
      intentVersionNo: 1,
      name: '写一个小工具',
      shortName: null,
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
        note: '自述只是主张，不是已验证的掌握。',
        combinedWithOthers: false,
      },
      evidenceConclusion: {
        kind: 'evidence_conclusion',
        status: 'not_established',
        objectiveProfiles: [],
        combinedPercentage: null,
        limitations: ['no_sealed_goal_version'],
        note: '尚未建立严格能力模型。',
        combinedWithOthers: false,
      },
    },
    components: ['activity_completion', 'task_completion', 'self_report', 'evidence_conclusion'],
    combinedPercentage: null,
    limitations: ['components_are_not_additive'],
  }
}

/** 新建表单六个字段的读取入口与「初始值」。 */
const CREATE_FIELDS = [
  { label: '名称', value: '' },
  { label: '简称（可选，等权展示）', value: '' },
  { label: '截止日期（可选，YYYY-MM-DD）', value: '' },
  { label: '周预算（分钟，可选）', value: '' },
  { label: '完成标准（可选）', value: '' },
] as const

/**
 * 本文件一律用「无定时器」的 userEvent。
 *
 * `userEvent.setup()` 默认 `delay: 0`：每次 pointer/keydown/keyup 之间都排一个
 * `setTimeout`。A1 要往五个输入框敲 26 个字符再选一次类型，累计上百次定时器往返，
 * 实测它因此成为全量里第三慢的用例（单文件 1.4s、全量 3.0s、CPU 争用 >4s），而
 * vitest 的默认 `testTimeout` 是 5000ms —— 这条用例在没有一条异步断言的情况下，
 * 唯一的非确定输入就是「这些定时器排完需要多久」。
 *
 * `delay: null` 只是不再在事件之间排队等时间：事件仍逐个派发，act 仍逐个提交，
 * 断言与产品行为一个字都没改。
 */
function setupUser() {
  return userEvent.setup({ delay: null })
}

const saveButton = () => screen.getByRole('button', { name: '保存目标' })
const cancelButton = () => screen.getByRole('button', { name: '取消' })

/** 每次 createGoal 实际发出的 request id（顺序与调用顺序一致）。 */
function sentRequestIds(): string[] {
  return createGoal.mock.calls.map((call) => String(call[0].goalId))
}

function expectCreateFormPristine() {
  for (const field of CREATE_FIELDS) {
    expect(screen.getByLabelText(field.label)).toHaveValue(field.value)
  }
  expect(screen.getByLabelText('目标类型')).toHaveValue('open_learning')
}

beforeEach(() => {
  vi.clearAllMocks()
  listGoals.mockResolvedValue({ goals: [], total: 0 })
  getGoalProgress.mockResolvedValue(projection())
})

/** 一个可关联的已密封、带资料的能力版本。 */
function candidate(overrides: Partial<EvidenceCandidate> = {}): EvidenceCandidate {
  return {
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
    ...overrides,
  }
}

function candidateList(candidates: EvidenceCandidate[]): EvidenceCandidateList {
  return {
    readOnly: true,
    candidates,
    total: candidates.length,
    limit: 50,
    limitations: ['candidates_are_sealed_material_versions_only'],
    note: '只有带资料且已密封的能力版本可以关联。',
  }
}

function linkWrite(): EvidenceLinkWrite {
  return {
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
      objectiveBindings: [
        {
          goalVersionId: 'goal_version_1',
          objectiveId: 'objective_1',
          objectiveVersionId: 'objective_version_1',
        },
      ],
    },
    goal: detail({
      strictModel: {
        goalVersionCount: 1,
        capabilityModel: 'sealed_versions_present',
        intentBinding: 'not_bound',
      },
    }),
  }
}

describe('GoalsPage 新建目标表单的意图闭环（T1-GOALFORM-01）', () => {
  it('A1 取消回到初始状态且不创建任何对象', async () => {
    const user = setupUser()
    renderGoals()

    // 初始状态下「取消」不可点（没有可取消的东西）。
    expect(cancelButton()).toBeDisabled()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.type(screen.getByLabelText('简称（可选，等权展示）'), '工具')
    await user.type(screen.getByLabelText('截止日期（可选，YYYY-MM-DD）'), '2026-11-30')
    await user.type(screen.getByLabelText('周预算（分钟，可选）'), '120')
    await user.type(screen.getByLabelText('完成标准（可选）'), '跑通一遍')
    await user.selectOptions(screen.getByLabelText('目标类型'), 'exam')
    expect(cancelButton()).toBeEnabled()

    await user.click(cancelButton())

    expectCreateFormPristine()
    expect(createGoal).not.toHaveBeenCalled()
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
    // 取消后焦点回到「名称」，可以直接重填。
    expect(screen.getByLabelText('名称')).toHaveFocus()
    // 显式预算：本用例一条异步断言都没有，唯一的非确定输入是「跑完要多久」。
    // 默认 testTimeout 5000ms 在 CPU 争用时实测会被触到（全量里这条是全库第三慢）。
    // 不写死一个隐形的 5s：真出问题应该表现为断言失败，而不是到点超时。
  }, 20000)

  it('A2 保存失败保留全部输入、显示错误、按钮恢复、不导航', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(new Error('保存失败'))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.type(screen.getByLabelText('简称（可选，等权展示）'), '工具')
    await user.type(screen.getByLabelText('截止日期（可选，YYYY-MM-DD）'), '2026-11-30')
    await user.click(saveButton())

    expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
    expect(screen.getByLabelText('简称（可选，等权展示）')).toHaveValue('工具')
    expect(screen.getByLabelText('截止日期（可选，YYYY-MM-DD）')).toHaveValue('2026-11-30')
    // 失败后可以再点保存（不锁死在 busy 上），也没有跳到详情。
    await waitFor(() => expect(saveButton()).toBeEnabled())
    expect(cancelButton()).toBeEnabled()
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
    expect(getGoal).not.toHaveBeenCalled()
  })

  it('A3 不改任何字段重试时复用同一个 request id', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(new Error('保存失败'))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')

    await user.click(saveButton())
    await waitFor(() => expect(createGoal).toHaveBeenCalledTimes(2))

    const [first, second] = sentRequestIds()
    expect(first).not.toBe('undefined')
    expect(second).toBe(first)
  })

  it('A4 改了字段就是新意图，用新的 request id', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(new Error('保存失败'))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')

    await user.type(screen.getByLabelText('名称'), '两')
    await user.click(saveButton())
    await waitFor(() => expect(createGoal).toHaveBeenCalledTimes(2))

    const [first, second] = sentRequestIds()
    expect(second).not.toBe(first)
    expect(createGoal.mock.calls[1][0].name).toBe('写一个小工具两')
  })

  it('A5 成功后表单清空、进详情，下次提交是新 request id', async () => {
    const user = setupUser()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1'))
    expect(createGoal).toHaveBeenCalledTimes(1)
    const [successId] = sentRequestIds()

    // 回到列表，再建一个新目标：id 不能复用上一次已用掉的那个。
    await user.click(screen.getAllByRole('link', { name: '返回目标列表' })[0])
    expectCreateFormPristine()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())
    await waitFor(() => expect(createGoal).toHaveBeenCalledTimes(2))

    const [first, second] = sentRequestIds()
    expect(first).toBe(successId)
    expect(second).not.toBe(successId)
  })

  it('A6 409 冲突：错误可见、输入保留、不导航、不自动重试', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(
      new client.GoalApiError('同一标识已存在。', 'IDEMPOTENCY_CONFLICT', 409),
    )
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())

    expect(await screen.findByRole('alert')).toHaveTextContent('同一标识已存在。')
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
    // 只发了用户点的那一次，没有隐藏的重试。
    expect(createGoal).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(saveButton()).toBeEnabled())
  })

  it('A6b 409 之后意图作废：下次显式提交用新 id，输入保留、不导航', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(
      new client.GoalApiError('同一标识已存在。', 'IDEMPOTENCY_CONFLICT', 409),
    )
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('同一标识已存在。')

    await user.click(saveButton())
    await waitFor(() => expect(createGoal).toHaveBeenCalledTimes(2))

    const [first, second] = sentRequestIds()
    // id 已被别的输入占用：原样重试会永远 409，所以这一次必须是新 id。
    expect(second).not.toBe(first)
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
    expect(screen.getByTestId('location')).toHaveTextContent('/goals')
  })

  it('A7 提交进行中「保存目标」与「取消」都禁用', async () => {
    const user = setupUser()
    // 永远不 settle：停在“写请求飞行中”这一帧。
    createGoal.mockReturnValue(new Promise<GoalDetail>(() => {}))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())

    await waitFor(() => expect(saveButton()).toBeDisabled())
    expect(cancelButton()).toBeDisabled()
    // 表单没有被清空（提交中清空会让用户以为已经成功）。
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
  })

  it('A9 creating 期间六个字段与两个按钮全禁用，敲字也改不了值', async () => {
    const user = setupUser()
    // 永远不 settle：停在“写请求飞行中”这一帧。
    createGoal.mockReturnValue(new Promise<GoalDetail>(() => {}))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())

    await waitFor(() => expect(saveButton()).toBeDisabled())
    for (const field of CREATE_FIELDS) {
      expect(screen.getByLabelText(field.label)).toBeDisabled()
    }
    expect(screen.getByLabelText('目标类型')).toBeDisabled()
    expect(cancelButton()).toBeDisabled()

    // 飞行中改不了字符 → 不会因为“改了又改回”换掉 request id。
    await user.type(screen.getByLabelText('名称'), '无法输入')
    expect(screen.getByLabelText('名称')).toHaveValue('写一个小工具')
  })

  it('A4b 改回原值也算改过：不复用被放弃的 id', async () => {
    const user = setupUser()
    createGoal.mockRejectedValue(new Error('保存失败'))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(saveButton())
    expect(await screen.findByRole('alert')).toHaveTextContent('保存失败')

    await user.type(screen.getByLabelText('名称'), '两')
    await user.type(screen.getByLabelText('名称'), '{Backspace}')
    await user.click(saveButton())
    await waitFor(() => expect(createGoal).toHaveBeenCalledTimes(2))

    const [first, second] = sentRequestIds()
    expect(createGoal.mock.calls[1][0].name).toBe('写一个小工具')
    expect(second).not.toBe(first)
  })
})

describe('GoalsPage 新建目标时关联已有能力证据（#392）', () => {
  it('勾选的已有能力版本在目标创建后显式关联，资料范围取所选版本的并集', async () => {
    const user = setupUser()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    listEvidenceCandidates.mockResolvedValue(candidateList([candidate()]))
    linkGoalEvidence.mockResolvedValue(linkWrite())
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(screen.getByRole('button', { name: '选择已有练习记录' }))
    const candidateCheckbox = await screen.findByRole('checkbox', { name: /回忆并写出/ })
    expect(candidateCheckbox.parentElement).toHaveTextContent(/已观察/)
    expect(candidateCheckbox.parentElement).not.toHaveTextContent(/observed/)
    await user.click(candidateCheckbox)
    expect(screen.getByText('已选 1 项')).toBeInTheDocument()
    await user.click(saveButton())

    await waitFor(() => expect(linkGoalEvidence).toHaveBeenCalledTimes(1))
    expect(linkGoalEvidence).toHaveBeenCalledWith('goal-1', {
      objectiveVersionIds: ['objective_version_1'],
      documentIds: ['doc-1'],
    })
    // 目标先建、证据再绑：两次请求都发生在同一次提交里。
    expect(createGoal).toHaveBeenCalledTimes(1)
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1'))
  })

  it('无资料的能力版本可勾选，资料范围为空但按版本关联（#719）', async () => {
    const user = setupUser()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    listEvidenceCandidates.mockResolvedValue(
      candidateList([
        candidate({
          objectiveVersionId: 'objective_version_free',
          actionText: '回忆三个必要条件',
          documentIds: [],
          documentTitles: [],
          learningUnitCount: 0,
          freshness: 'not_applicable',
        }),
      ]),
    )
    linkGoalEvidence.mockResolvedValue(linkWrite())
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(screen.getByRole('button', { name: '选择已有练习记录' }))
    const freeCheckbox = await screen.findByRole('checkbox', { name: /回忆三个必要条件/ })
    expect(freeCheckbox.parentElement).toHaveTextContent(/无资料（按版本身份关联）/)
    expect(freeCheckbox).toBeEnabled()
    await user.click(freeCheckbox)
    await user.click(saveButton())

    await waitFor(() => expect(linkGoalEvidence).toHaveBeenCalledTimes(1))
    expect(linkGoalEvidence).toHaveBeenCalledWith('goal-1', {
      objectiveVersionIds: ['objective_version_free'],
      documentIds: [],
    })
  })

  it('没有勾选任何版本就只创建目标，不发关联请求', async () => {
    const user = setupUser()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    listEvidenceCandidates.mockResolvedValue(candidateList([candidate()]))
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(screen.getByRole('button', { name: '选择已有练习记录' }))
    await screen.findByRole('checkbox', { name: /回忆并写出/ })
    await user.click(saveButton())

    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1'))
    expect(createGoal).toHaveBeenCalledTimes(1)
    expect(linkGoalEvidence).not.toHaveBeenCalled()
  })

  it('资料已重新解析的版本不可勾选，也不进关联请求', async () => {
    const user = setupUser()
    const created = detail()
    createGoal.mockResolvedValue(created)
    getGoal.mockResolvedValue(created)
    listEvidenceCandidates.mockResolvedValue(
      candidateList([candidate({ freshness: 'stale', linkable: false })]),
    )
    renderGoals()

    await user.type(screen.getByLabelText('名称'), '写一个小工具')
    await user.click(screen.getByRole('button', { name: '选择已有练习记录' }))
    const checkbox = await screen.findByRole('checkbox', { name: /资料已重新解析/ })
    expect(checkbox).toBeDisabled()

    await user.click(saveButton())
    await waitFor(() => expect(screen.getByTestId('location')).toHaveTextContent('/goals/goal-1'))
    expect(linkGoalEvidence).not.toHaveBeenCalled()
  })
})
