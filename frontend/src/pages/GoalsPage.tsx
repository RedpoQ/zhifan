import { useCallback, useEffect, useMemo, useRef, useState, type ChangeEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { BudgetConflictPanel } from '@/components/goals/BudgetConflictPanel'
import { CompletionConfirmationNotice } from '@/components/goals/CompletionConfirmationNotice'
import { ExternalLearningForm } from '@/components/goals/ExternalLearningForm'
import { GoalCard } from '@/components/goals/GoalCard'
import { ProgressPanel } from '@/components/goals/ProgressPanel'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { PageHeader } from '@/components/ui/page-header'
import { Input } from '@/components/ui/input'
import { SURFACE_BLOCK, SURFACE_SECTION } from '@/components/ui/surface'
import { CARD_TITLE, SUBSECTION_TITLE } from '@/components/ui/typography'
import {
  GOAL_KIND_LABELS,
  LIFECYCLE_LABELS,
  TASK_STATUS_LABELS,
  acceptPlan,
  changeGoalLifecycle,
  confirmGoalCompletion,
  createGoal,
  createGoalCapability,
  createGoalPhase,
  getBudgetConflicts,
  getGoal,
  getGoalProgress,
  GoalApiError,
  linkGoalEvidence,
  listEvidenceCandidates,
  listGoals,
  proposePlan,
  updateGoalIntent,
  updatePlanTask,
  type BudgetConflictResult,
  type EvidenceCandidate,
  type EvidenceLinkInput,
  type GoalDetail,
  type GoalKind,
  type GoalProgress,
  type GoalSummary,
  type GoalWrite,
  type LifecycleStatus,
  type TaskStatus,
} from '@/lib/clients/goals'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
import { GOALS_PATH, goalDetailPath } from '@/lib/routes'

/**
 * Minimal goals workspace.
 *
 * 一个分区、两个路径：`/goals` 是列表，`/goals/:goalId` 是详情深链（不是第五个
 * 导航项）。**目标身份只来自 URL**：刷新同一个 URL 还是同一个对象；从列表进入
 * 详情再返回，列表不被重新拉取或兜底重置——列表始终显示全部目标。
 * 详情读不到就留在页面上报错并给出返回列表入口，绝不静默跳到别的目标。
 *
 * Three product rules are visible here, not hidden in the layout:
 * - a goal can be created with only a name and a kind;
 * - the short name is shown next to the full name with equal weight;
 * - finishing a plan task never marks the goal complete — the goal keeps its own
 *   lifecycle, and a goal without sealed versions says so instead of pretending.
 */
/** 新建表单的默认类型（也是“初始状态”的一部分：取消后要回到它）。 */
const DEFAULT_GOAL_KIND: GoalKind = 'open_learning'

/**
 * 409 的语义是“这个 request id 已经绑在别的输入上了”，原样重试必然再失败。
 * 其余失败（网络、5xx、校验）都是真·瞬态，重试必须复用同一 id。
 */
function isIdempotencyConflict(reason: unknown): boolean {
  return (
    reason instanceof GoalApiError &&
    (reason.code === 'IDEMPOTENCY_CONFLICT' || reason.status === 409)
  )
}

/** 生命周期文案只从 `LIFECYCLE_LABELS` 取；`unspecified` 没有标签，说“状态未知”。 */
function lifecycleLabel(status: LifecycleStatus | 'unspecified'): string {
  return status === 'unspecified' ? '状态未知' : LIFECYCLE_LABELS[status]
}

/**
 * 可观察进度：只复述 `/progress` 投影里的真实计数（完成/总数、活动次数、自报
 * 条数），**不合成百分比**——载荷里的 `combinedPercentage` 恒为 `null`，这里也
 * 不从头算一个。投影读不到就说“还没读回来”，不画 0/0。
 */
function observableProgressLines(progress: GoalProgress | null): string[] {
  if (!progress) return ['进度还没有读回来：这里不填 0，也不估一个数字。']
  const { taskCompletion, activityCompletion, selfReport, evidenceConclusion } = progress.progress
  const done = taskCompletion.byStatus.done ?? 0
  return [
    taskCompletion.planRevisionNo === null
      ? '任务：尚无已采纳计划，完成数不适用'
      : `任务：第 ${taskCompletion.planRevisionNo} 版计划，完成 ${done}/${taskCompletion.tasks}`,
    `活动记录：${activityCompletion.activities} 次${
      activityCompletion.recordedMinutes === null
        ? '（时长未记录）'
        : `，记录 ${activityCompletion.recordedMinutes} 分钟`
    }`,
    `自报记录：${selfReport.records} 条（未验证，不等于掌握）`,
    evidenceConclusion.status === 'not_established'
      ? '练习证据：暂无记录（不等于能力为零）'
      : `练习证据：已关联 ${evidenceConclusion.objectiveProfiles.length} 项可核验练习`,
  ]
}

const COVERAGE_STATUS_LABELS: Record<string, string> = {
  observed: '已观察',
  unobserved: '未观察',
  unknown: '来源已变化',
}

function coverageStatusLabel(status: string | null | undefined): string {
  return COVERAGE_STATUS_LABELS[status ?? 'unknown'] ?? '来源已变化'
}

function evidenceLines(
  progress: GoalProgress | null,
): Array<{ key: string; text: string; objectiveVersionId?: string }> {
  if (!progress) {
    return [{ key: 'loading', text: '练习证据还没读回来：这里不填“无证据”。' }]
  }
  const evidence = progress.progress.evidenceConclusion
  if (evidence.status === 'not_established') {
    return [
      {
        key: 'not_established',
        text: '还没有关联可核验的练习记录：证据不足，不等于能力为零。',
      },
    ]
  }
  const lines: Array<{ key: string; text: string; objectiveVersionId?: string }> = [
    {
      key: 'header',
      text: `已关联第 ${evidence.goalVersionNo ?? '未知'} 版目标的练习记录（共 ${evidence.objectiveProfiles.length} 项）`,
    },
  ]
  evidence.objectiveProfiles.forEach((profile, idx) => {
    lines.push({
      key: profile.objectiveVersionId,
      objectiveVersionId: profile.objectiveVersionId,
      text:
        profile.status === 'unavailable'
          ? `第 ${idx + 1} 项练习：暂不可用`
          : `第 ${idx + 1} 项练习：${
              profile.supported
                ? `有 ${profile.supportingCount ?? 0} 条支持证据`
                : '暂无支持证据'
            }${
              profile.contested
                ? ` · ${profile.counterCount ?? 0} 条反例`
                : ' · 无反例'
            } · 覆盖 ${coverageStatusLabel(profile.coverageStatus)}`,
    })
  })
  lines.push({ key: 'note', text: '每项练习单独记录，不合成掌握率。' })
  return lines
}

function evidenceCandidateLabel(candidate: EvidenceCandidate): string {
  // 无资料的能力版本（#719）按版本身份关联，没有资料可列。
  const documents =
    candidate.documentTitles.length > 0
      ? candidate.documentTitles.join('、')
      : candidate.documentIds.length > 0
        ? candidate.documentIds.join('、')
        : '无资料（按版本身份关联）'
  const claim = candidate.claimProfile
    ? `${candidate.claimProfile.supported ? '有支持证据' : '暂无支持证据'} · 覆盖 ${coverageStatusLabel(
        candidate.claimProfile.coverageStatus,
      )}`
    : '暂不可用'
  return `${candidate.actionText} · 资料 ${documents} · ${claim}${
    candidate.linkable ? '' : '（资料已重新解析，不能关联）'
  }`
}

/**
 * 把勾选变成请求：只送用户真的能勾上的版本，资料范围取这些版本的并集。
 * 不发“猜出来的”归属：勾选为空时返回 `null`，调用方必须显式处理。
 */
function evidenceLinkInput(
  candidates: EvidenceCandidate[],
  selected: string[],
): EvidenceLinkInput | null {
  const chosen = candidates.filter(
    (candidate) => selected.includes(candidate.objectiveVersionId) && candidate.linkable,
  )
  if (chosen.length === 0) return null
  return {
    objectiveVersionIds: chosen.map((candidate) => candidate.objectiveVersionId),
    documentIds: [...new Set(chosen.flatMap((candidate) => candidate.documentIds))],
  }
}

/** 候选版本勾选列表（新建表单与目标详情共用同一形状，各自持有选择）。 */
function EvidenceCandidateList({
  candidates,
  selected,
  disabled,
  onToggle,
}: {
  candidates: EvidenceCandidate[]
  selected: string[]
  disabled: boolean
  onToggle: (objectiveVersionId: string) => void
}) {
  return (
    <ul className="space-y-1 text-sm">
      {candidates.map((candidate) => (
        <li key={candidate.objectiveVersionId}>
          <label className="flex items-start gap-2">
            <input
              type="checkbox"
              checked={selected.includes(candidate.objectiveVersionId)}
              disabled={disabled || !candidate.linkable}
              onChange={() => onToggle(candidate.objectiveVersionId)}
            />
            <span>{evidenceCandidateLabel(candidate)}</span>
          </label>
        </li>
      ))}
    </ul>
  )
}

/**
 * 下一步行动：只从目标自己的真实状态推导（生命周期、是否有意图版本、完成标准、
 * 当前计划里的任务状态）。不提供这一版界面做不到的动作，也不把“完成了几个任务”
 * 译成“完成度”。
 */
function nextActionLines(detail: GoalDetail): string[] {
  const status = detail.lifecycleStatus
  if (status === 'completed' || status === 'archived') {
    return ['这个目标已经结束：记录只读保留，不需要新的行动。']
  }
  const lines: string[] = []
  if (status === 'paused') lines.push('目标已暂停：需要继续时点列表里的「继续」。')
  if (!detail.intent) {
    lines.push('还没有填写目标内容与完成条件。')
  } else if (!detail.intent.completionCriteria?.trim()) {
    lines.push('完成标准尚未填写：目标仍可推进，只是完成时没有可核对的条件。')
  }
  const tasks = detail.plan?.tasks ?? []
  const inProgress = tasks.find((task) => task.status === 'in_progress')
  const todo = tasks.find((task) => task.status === 'todo')
  if (!detail.plan) {
    lines.push('还没有已采纳的计划：在下方「当前计划」里保存一份建议并采纳。')
  } else if (inProgress) {
    lines.push(`继续进行中的任务：「${inProgress.title}」`)
  } else if (todo) {
    lines.push(`开始下一项待开始任务：「${todo.title}」`)
  } else if (tasks.length > 0) {
    lines.push('当前计划的每一项都已结束（完成/跳过/取消）：核对完成条件后再决定目标是否完成。')
  }
  // 计划里没有任何任务且完成标准已填：不造一个动作，也不留空白卡。
  if (lines.length === 0) {
    lines.push('当前没有等待你推进的动作：目标内容、完成标准与计划都已就绪。')
  }
  return lines
}

/**
 * 完成条件的写入前置与冲突文案（单一所有者：初次保存与冲突重试共用）。
 *
 * 空条件不发送：只有追加版本的接口，没有清空/回滚，也不让重新确认失去对象。
 */
const CRITERIA_EMPTY_ERROR = '完成条件不能为空。'
const CRITERIA_CONFLICT_ERROR =
  '完成条件已在别处更新：你的草稿保留在输入框里。可以读取最新版本，或保留你的修改重试（重试前会重新读取版本）。'

function criteriaDraftProblem(draft: string): string | null {
  return draft.trim() ? null : CRITERIA_EMPTY_ERROR
}

/**
 * 目标详情一次写请求的相位（完成条件与重新确认共用）。
 *
 * - `pending`：请求在飞，按钮锁住；
 * - `refreshing`：409 之后正在重读，错误文案已经要给用户看，但锁还没放开；
 * - `failed`：这次写入失败，可以原地重试；
 * - `conflict`：版本号已被别人换掉，只能由用户显式选“读取最新版本”或
 *   “保留我的修改重试”。
 *
 * 相位互斥，所以 `pending && conflict`、`pending && error` 这两种非法组合
 * 在类型层写不出来（#578 R-11）。
 */
type DetailWrite =
  | { goalId: string; phase: 'pending' }
  | { goalId: string; phase: 'refreshing'; error: string }
  | { goalId: string; phase: 'failed'; error: string }
  | { goalId: string; phase: 'conflict'; error: string }

/** 重新确认没有 409 分支：冲突只能引导用户重读详情。 */
type ReconfirmWrite = Extract<DetailWrite, { phase: 'pending' | 'refreshing' | 'failed' }>
/** 完成条件编辑没有 `refreshing`：冲突后由用户显式点两个选项。 */
type CriteriaWrite = Extract<DetailWrite, { phase: 'pending' | 'failed' | 'conflict' }>

/** 写请求是否还锁着入口（`refreshing` 也算：重读期间按钮看起来可点是假可用）。 */
function isWritePending(write: DetailWrite | null): boolean {
  return write?.phase === 'pending' || write?.phase === 'refreshing'
}

/** 要展示的错误文案；`pending` 没有。 */
function writeErrorOf(write: DetailWrite | null): string | null {
  return write && write.phase !== 'pending' ? write.error : null
}

/** `data-criteria-write-status` 的对外状态词（既有契约：idle / pending / conflict / error）。 */
function criteriaWriteStatus(write: CriteriaWrite | null): string {
  switch (write?.phase) {
    case 'pending':
      return 'pending'
    case 'conflict':
      return 'conflict'
    case 'failed':
      return 'error'
    default:
      return 'idle'
  }
}

export function GoalsPage() {
  const { goalId: routeGoalId } = useParams<{ goalId: string }>()
  const navigate = useNavigate()
  // 选中的目标 = URL 里的 goalId；不用数组下标、不用名称。
  const selectedId = routeGoalId ?? null
  // 一次渲染一个“今天”，同一屏所有卡片共用（时钟不在这里轮询）。
  const clock = useMemo(() => readClock(), [])

  const [goals, setGoals] = useState<GoalSummary[]>([])
  const [listStatus, setListStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  // 最近看过的目标：返回列表后仍高亮来源卡片，不因“没选中”而满血重置。
  const [lastViewedId, setLastViewedId] = useState<string | null>(null)
  // 详情按“属于哪个 goalId”存：换 URL 或没读回来时它自然不成立，不需要在
  // effect 里同步重置 state。
  const [loadedGoal, setLoadedGoal] = useState<{
    goalId: string
    token: number
    detail: GoalDetail
  } | null>(null)
  const [goalFailure, setGoalFailure] = useState<{
    goalId: string
    token: number
    message: string
  } | null>(null)
  const [progressRecord, setProgressRecord] = useState<{
    goalId: string
    progress: GoalProgress
  } | null>(null)
  const [detailToken, setDetailToken] = useState(0)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // 只覆盖 create 这一个写请求：飞行中锁住新建表单本体（含输入框），
  // 但不复用全局 busy——页面上其它分区的动作不应该连带锁住这张表单。
  const [creating, setCreating] = useState(false)
  // 重新确认：请求与状态所有权都在页面，卡片只负责展示与转交点击。
  const [reconfirmState, setReconfirmState] = useState<ReconfirmWrite | null>(null)
  const [reconfirmSuccess, setReconfirmSuccess] = useState('')
  // 完成条件就地编辑（设计 B §8.2）：草稿、写入状态与公告都归页面所有，
  // 按钮/输入框只是受控展示。`goalId` 跟着状态走，换目标时不会串台。
  const [criteriaEditor, setCriteriaEditor] = useState<{ goalId: string; draft: string } | null>(null)
  const [criteriaState, setCriteriaState] = useState<CriteriaWrite | null>(null)
  const [criteriaNotice, setCriteriaNotice] = useState<{ goalId: string; text: string } | null>(null)
  const criteriaInFlight = useRef(false)
  // 生命周期写入成功后的公告：状态变化要看得见（不只是卡片上一个词换了）。
  const [lifecycleNotice, setLifecycleNotice] = useState('')
  // 单飞锁用 ref：按钮被点得比一次渲染还快时，state 仍是旧的。
  const reconfirmInFlight = useRef(false)
  // 新建表单同理：同 tick 的第二次点击不得再发一份 createGoal（D-31）。
  const createInFlight = useRef(false)

  // 新建表单的一次「提交意图」= 一组未被修改的输入，配一个 request id。
  // id 只活在这个组件里：不进 store、不进 URL、不持久化。后端按 `goalId` 幂等，
  // 所以失败后原样重试复用同一 id，任何字段改动 / 取消 / 成功都作废它。
  const createRequestId = useRef(crypto.randomUUID())
  const nameInputRef = useRef<HTMLInputElement>(null)

  const [name, setName] = useState('')
  const [shortName, setShortName] = useState('')
  const [goalKind, setGoalKind] = useState<GoalKind>(DEFAULT_GOAL_KIND)
  const [deadline, setDeadline] = useState('')
  const [weeklyBudget, setWeeklyBudget] = useState('')
  const [completionCriteria, setCompletionCriteria] = useState('')
  // 可关联的已有能力版本：只在用户点「选择已有可核验版本」时读取，不在挂载时
  // 多打一次请求。新建表单与详情各自持有勾选，共用同一份候选列表。
  const [candidateState, setCandidateState] = useState<{
    status: 'idle' | 'loading' | 'ready' | 'error'
    candidates: EvidenceCandidate[]
    error: string | null
  }>({ status: 'idle', candidates: [], error: null })
  const [createEvidence, setCreateEvidence] = useState<string[]>([])
  const [detailEvidence, setDetailEvidence] = useState<string[]>([])

  const [capabilityName, setCapabilityName] = useState('')
  const [phaseName, setPhaseName] = useState('')
  const [planTitle, setPlanTitle] = useState('')
  const [planTasks, setPlanTasks] = useState('')
  const [availableMinutes, setAvailableMinutes] = useState('')
  const [budgetResult, setBudgetResult] = useState<BudgetConflictResult | null>(null)

  const loadGoals = useCallback(async () => {
    const result = await listGoals()
    setGoals(result.goals)
    setListStatus('ready')
    return result.goals
  }, [])

  /** 详情重新读取（写操作之后）：不碰列表，不动 URL。 */
  const reloadDetail = useCallback(() => setDetailToken((token) => token + 1), [])

  // 列表只在挂载时读一次：在列表↔详情之间来回走不重拉、不重置滚动/选中。
  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const result = await listGoals()
        if (cancelled) return
        setGoals(result.goals)
        setListStatus('ready')
      } catch (reason) {
        if (cancelled) return
        setListStatus('error')
        setError(messageOf(reason))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [])

  // 详情完全由 URL 驱动：换 goalId 就重读；没读回来之前不展示旧目标的详情。
  useEffect(() => {
    if (!routeGoalId) return
    let cancelled = false
    const token = detailToken

    void (async () => {
      try {
        const loaded = await getGoal(routeGoalId)
        if (cancelled) return
        setLoadedGoal({ goalId: loaded.id, token, detail: loaded })
        setGoalFailure(null)
        setLastViewedId(loaded.id)
        try {
          const progress = await getGoalProgress(loaded.id)
          if (!cancelled) setProgressRecord({ goalId: loaded.id, progress })
        } catch (reason) {
          // 进度只读投影读不到，不影响详情本体，也不假装没有进度。
          if (!cancelled) setError(messageOf(reason))
        }
      } catch (reason) {
        if (!cancelled) {
          setGoalFailure({ goalId: routeGoalId, token, message: messageOf(reason) })
        }
      }
    })()

    return () => {
      cancelled = true
    }
  }, [routeGoalId, detailToken])

  async function run(action: () => Promise<void>) {
    setBusy(true)
    // 一次新的写入开始 = 上一条结果不再代表「最新」：错误与生命周期公告都清掉。
    // 不能只清错误：先成功后失败时，旧的成功公告会挂在新的错误旁边，读者会把它
    // 当成这次失败的结果（审查第 2 轮 I3，已用渲染测试证伪）。
    setError('')
    setLifecycleNotice('')
    try {
      await action()
    } catch (reason) {
      setError(messageOf(reason))
    } finally {
      setBusy(false)
    }
  }

  /** 上一个提交意图作废：下一次提交带新的 request id。 */
  function renewCreateRequestId() {
    createRequestId.current = crypto.randomUUID()
  }

  /**
   * 新建表单的字段绑定：一次编辑就是一次新意图。
   * 刻意不比较“改回了原值”——改过就算作废，避免复用已被放弃的 id。
   */
  function createField<T extends HTMLInputElement | HTMLSelectElement>(
    apply: (value: string) => void,
  ) {
    return (event: ChangeEvent<T>) => {
      apply(event.target.value)
      // 任一字段被编辑 → 上一个提交意图作废（这里只决定 id，不参与渲染）。
      createRequestId.current = crypto.randomUUID()
    }
  }

  function resetCreateForm() {
    setName('')
    setShortName('')
    setGoalKind(DEFAULT_GOAL_KIND)
    setDeadline('')
    setWeeklyBudget('')
    setCompletionCriteria('')
    setCreateEvidence([])
    // 成功或取消之后，下一份新建表单必须是新意图（不复用刚用掉的 id）。
    renewCreateRequestId()
  }

  const createFormPristine =
    name === '' &&
    shortName === '' &&
    goalKind === DEFAULT_GOAL_KIND &&
    deadline === '' &&
    weeklyBudget === '' &&
    completionCriteria === '' &&
    createEvidence.length === 0

  /** 明确取消：表单回初始状态、清掉创建错误、焦点回到名称；不发出任何写请求。 */
  function cancelCreate() {
    resetCreateForm()
    setError('')
    nameInputRef.current?.focus()
  }

  /** 读取可关联的已有能力版本；失败时就地说清，不假装“没有候选”。 */
  async function loadCandidateVersions() {
    setCandidateState((current) => ({ ...current, status: 'loading', error: null }))
    try {
      const result = await listEvidenceCandidates()
      setCandidateState({ status: 'ready', candidates: result.candidates, error: null })
    } catch (reason) {
      setCandidateState({ status: 'error', candidates: [], error: messageOf(reason) })
    }
  }

  function toggleCreateEvidence(objectiveVersionId: string) {
    setCreateEvidence((current) =>
      current.includes(objectiveVersionId)
        ? current.filter((id) => id !== objectiveVersionId)
        : [...current, objectiveVersionId],
    )
    // 任何字段/勾选改动都是新意图：复用旧 request id 会把新输入发成重放。
    renewCreateRequestId()
  }

  function toggleDetailEvidence(objectiveVersionId: string) {
    setDetailEvidence((current) =>
      current.includes(objectiveVersionId)
        ? current.filter((id) => id !== objectiveVersionId)
        : [...current, objectiveVersionId],
    )
  }

  /** 显式把勾选的已有版本关联到目标；关联本身不产生证据。 */
  async function linkSelectedEvidence(goalId: string) {
    const evidence = evidenceLinkInput(candidateState.candidates, detailEvidence)
    if (evidence === null) {
      setError('请先选择至少一条可关联的练习记录。')
      return
    }
    await run(async () => {
      await linkGoalEvidence(goalId, evidence)
      setDetailEvidence([])
      reloadDetail()
    })
  }

  async function submitCreate() {
    // 同一次提交意图只能有一个在飞请求：第二次点击直接返回，不会用同一个
    // `createRequestId` 再发一遍（后端会当成重放，但没必要多跑一次往返）。
    if (createInFlight.current) return
    createInFlight.current = true
    // 飞行中不允许编辑字段：改了字符会换掉 request id，响应丢失时就可能用新 id
    // 再建一个同 payload 的对象（MINOR-1）。
    setCreating(true)
    try {
      await submitCreateIntent()
    } finally {
      createInFlight.current = false
      setCreating(false)
    }
  }

  async function submitCreateIntent() {
    await run(async () => {
      // 勾选的关联与目标创建分开提交：目标先存在，证据再显式绑定上去。
      const evidence = evidenceLinkInput(candidateState.candidates, createEvidence)
      let created: GoalDetail
      try {
        created = await createGoal({
          // 同一意图的重试复用同一 id（幂等）；改动过字段的提交已是新意图。
          goalId: createRequestId.current,
          name,
          goalKind,
          shortName: shortName.trim() ? shortName.trim() : null,
          deadline: deadline.trim() ? deadline.trim() : null,
          weeklyBudgetMinutes: weeklyBudget.trim() ? Number(weeklyBudget) : null,
          completionCriteria: completionCriteria.trim() ? completionCriteria.trim() : null,
        })
      } catch (reason) {
        // 把表单锁死不算“幂等”：id 已被别的输入占用，就当场作废这个意图。
        if (isIdempotencyConflict(reason)) renewCreateRequestId()
        throw reason
      }
      resetCreateForm()
      await loadGoals()
      // 成功后进入该目标的详情深链；身份来自 URL，不靠本地下标。
      navigate(goalDetailPath(created.id))
      if (evidence !== null) {
        try {
          await linkGoalEvidence(created.id, evidence)
        } catch (reason) {
          // 目标已经建好了：不假装一起失败，也不静默吞掉证据没绑上。
          throw new Error(`目标已创建，但证据关联失败：${messageOf(reason)}`, { cause: reason })
        }
        reloadDetail()
      }
    })
  }

  function selectGoal(goalId: string) {
    setError('')
    setReconfirmSuccess('')
    navigate(goalDetailPath(goalId))
  }

  /**
   * 写响应里的 `goal` 是事务内详情：列表投影与详情卡都以它为准，不拿请求参数
   * 拼一个「应该是什么样」。重新确认与完成条件编辑共用这一个入口。
   */
  function applyWrittenGoal(goal: GoalDetail) {
    setGoals((current) =>
      current.map((item) =>
        item.id === goal.id
          ? {
              ...item,
              intentStatus: goal.intentStatus,
              name: goal.intent?.name ?? item.name,
              shortName: goal.intent?.shortName ?? item.shortName,
              goalKind: goal.intent?.goalKind ?? item.goalKind,
              deadline: goal.intent?.deadline ?? item.deadline,
              weeklyBudgetMinutes:
                goal.intent?.weeklyBudgetMinutes ?? item.weeklyBudgetMinutes,
              intentVersionNo: goal.intent?.versionNo ?? item.intentVersionNo,
              lifecycleStatus: goal.lifecycleStatus,
              completionConfirmation: goal.completionConfirmation,
            }
          : item,
      ),
    )
    setLoadedGoal((current) =>
      current && current.goalId === goal.id ? { ...current, detail: goal } : current,
    )
  }

  /**
   * 重新确认完成条件（`POST .../completion-confirmation`）。
   *
   * 先读 Detail 拿 `intent.versionNo`——列表投影不带可写版本号，版本号不能猜；
   * 然后只把它作为 `expectedIntentVersionNo` 发出去。成功以响应里的 `goal` 为准，
   * 失败（409 / 404 / 422 / 网络）一律不得显示成已确认。
   */
  async function reconfirmCompletion(goalId: string) {
    // 单飞：飞行中再点（同一张或别的卡片）不会发出第二个请求。
    if (reconfirmInFlight.current) return
    reconfirmInFlight.current = true
    setReconfirmSuccess('')
    setReconfirmState({ goalId, phase: 'pending' })
    try {
      const fresh = await getGoal(goalId)
      const versionNo = fresh.intent?.versionNo
      if (versionNo === undefined) {
        setReconfirmState({
          goalId,
          phase: 'failed',
          error: '该目标还没有完成条件，无法确认完成条件。',
        })
        return
      }
      const written = await confirmGoalCompletion(goalId, {
        expectedIntentVersionNo: versionNo,
      })
      // 只拿响应里的 goal 说话：它已经是写入后的事务内详情。
      applyWrittenGoal(written.goal)
      setReconfirmState(null)
      setReconfirmSuccess(
        written.status === 'already_confirmed'
          ? '完成条件此前已确认，无需重复确认。'
          : '完成条件已重新确认。',
      )
    } catch (reason) {
      // 409 = 读到的版本已经被更新的条件取代：如实说“已被更新”，并真的重读一遍。
      if (
        reason instanceof GoalApiError &&
        (reason.status === 409 || reason.code === 'REVISION_CONFLICT')
      ) {
        const conflictError = '完成条件已被更新，请刷新后重试。'
        // 保持 pending 直到重读结束：刷新期间按钮看起来可点、点了却被单飞锁静默
        // 忽略，是最糟的一种「假可用」。错误文案先在重读期间就显示出来。
        setReconfirmState({ goalId, phase: 'refreshing', error: conflictError })
        await refreshAfterReconfirmConflict()
        setReconfirmState({ goalId, phase: 'failed', error: conflictError })
        return
      }
      setReconfirmState({ goalId, phase: 'failed', error: reconfirmErrorMessage(reason) })
    } finally {
      reconfirmInFlight.current = false
    }
  }

  /** 409 之后的数据刷新：刷新失败也不能把 409 说成成功或抹掉它的文案。 */
  async function refreshAfterReconfirmConflict() {
    try {
      await loadGoals()
    } catch {
      setListStatus('error')
    }
    reloadDetail()
  }

  /**
   * 完成条件就地编辑（设计 B §8.2 / `POST /api/goals/{id}/intent`）。
   *
   * 写只发 `completionCriteria` + 刚读到的 `expectedVersionNo`：后端按版本追加新的
   * 意图版本（`goal_intent_service.update_goal`），完成确认因而派生为
   * `reconfirm_required`——这一点必须在同一次交互里说出来。
   * 409 不自动重试：保留草稿，两个选择都由用户显式点。
   */
  function beginCriteriaEdit(goal: GoalDetail) {
    setCriteriaEditor({ goalId: goal.id, draft: goal.intent?.completionCriteria ?? '' })
    setCriteriaState(null)
    setCriteriaNotice(null)
  }

  function cancelCriteriaEdit() {
    setCriteriaEditor(null)
    setCriteriaState(null)
  }

  /** 真正写一次：成功/冲突/失败的处理只写在这里，两个入口（初次保存、重试）共用。 */
  async function submitCriteriaChange(goalId: string, draft: string, versionNo: number) {
    try {
      const written = await updateGoalIntent(goalId, {
        completionCriteria: draft.trim(),
        expectedVersionNo: versionNo,
      })
      applyWrittenGoal(written.goal)
      setCriteriaEditor(null)
      setCriteriaState(null)
      const savedVersion = written.goal.intent?.versionNo ?? versionNo + 1
      setCriteriaNotice({
        goalId,
        text:
          written.status === 'unchanged'
            ? '完成条件没有变化，未保存新版本。'
            : `完成条件已保存为第 ${savedVersion} 版；之前那次确认因此失效，需要重新确认。`,
      })
    } catch (reason) {
      if (
        reason instanceof GoalApiError &&
        (reason.status === 409 || reason.code === 'REVISION_CONFLICT')
      ) {
        setCriteriaState({ goalId, phase: 'conflict', error: CRITERIA_CONFLICT_ERROR })
        return
      }
      setCriteriaState({
        goalId,
        phase: 'failed',
        error: `完成条件保存失败：${messageOf(reason)}`,
      })
    } finally {
      criteriaInFlight.current = false
    }
  }

  async function saveCompletionCriteria(goal: GoalDetail) {
    if (criteriaInFlight.current) return
    const editor = criteriaEditor?.goalId === goal.id ? criteriaEditor : null
    const versionNo = goal.intent?.versionNo
    if (!editor || versionNo === undefined) {
      setCriteriaState({
        goalId: goal.id,
        phase: 'failed',
        error: '这个目标还没有目标设定，无法保存完成条件。',
      })
      return
    }
    const problem = criteriaDraftProblem(editor.draft)
    if (problem) {
      setCriteriaState({ goalId: goal.id, phase: 'failed', error: problem })
      return
    }
    criteriaInFlight.current = true
    setCriteriaNotice(null)
    setCriteriaState({ goalId: goal.id, phase: 'pending' })
    await submitCriteriaChange(goal.id, editor.draft, versionNo)
  }

  /** 409 分支①：真的重读详情，把输入框换成最新条件（不写库）。 */
  async function readLatestCriteria(goalId: string) {
    if (criteriaInFlight.current) return
    criteriaInFlight.current = true
    setCriteriaState({ goalId, phase: 'pending' })
    try {
      const fresh = await getGoal(goalId)
      applyWrittenGoal(fresh)
      setCriteriaEditor({ goalId, draft: fresh.intent?.completionCriteria ?? '' })
      setCriteriaState(null)
      setCriteriaNotice({
        goalId,
        text: `已读取最新版本：第 ${fresh.intent?.versionNo ?? '未知'} 版；输入框已换成最新完成条件。`,
      })
    } catch (reason) {
      setCriteriaState({
        goalId,
        phase: 'conflict',
        error: `读取最新版本失败：${messageOf(reason)}`,
      })
    } finally {
      criteriaInFlight.current = false
    }
  }

  /** 409 分支②：先重读拿最新版本号，再用同一份草稿重试（用户显式点击，不自动重试）。 */
  async function retryCriteriaChange(goalId: string) {
    if (criteriaInFlight.current) return
    const editor = criteriaEditor?.goalId === goalId ? criteriaEditor : null
    if (!editor) return
    const problem = criteriaDraftProblem(editor.draft)
    if (problem) {
      setCriteriaState({ goalId, phase: 'conflict', error: problem })
      return
    }
    criteriaInFlight.current = true
    setCriteriaState({ goalId, phase: 'pending' })
    let fresh: GoalDetail
    try {
      fresh = await getGoal(goalId)
    } catch (reason) {
      criteriaInFlight.current = false
      setCriteriaState({
        goalId,
        phase: 'conflict',
        error: `重试前读取最新版本失败：${messageOf(reason)}`,
      })
      return
    }
    applyWrittenGoal(fresh)
    const versionNo = fresh.intent?.versionNo
    if (versionNo === undefined) {
      criteriaInFlight.current = false
      setCriteriaState({
        goalId,
        phase: 'conflict',
        error: '这个目标还没有目标设定，无法保存完成条件。',
      })
      return
    }
    await submitCriteriaChange(goalId, editor.draft, versionNo)
  }

  async function changeLifecycle(status: LifecycleStatus) {
    if (!selectedId) return
    await run(async () => {
      const written = await changeGoalLifecycle(selectedId, { status })
      await loadGoals()
      reloadDetail()
      announceLifecycle(written)
    })
  }

  /** 公告用响应体里的目标状态，不用请求参数猜：`unchanged` 时两者可能不一致。 */
  function announceLifecycle(written: GoalWrite) {
    setLifecycleNotice(`目标状态已更新为「${lifecycleLabel(written.goal.lifecycleStatus)}」`)
  }

  async function addCapability() {
    if (!selectedId || !capabilityName.trim()) return
    await run(async () => {
      await createGoalCapability(selectedId, { name: capabilityName.trim() })
      setCapabilityName('')
      reloadDetail()
    })
  }

  async function addPhase() {
    if (!selectedId || !phaseName.trim()) return
    await run(async () => {
      await createGoalPhase(selectedId, { name: phaseName.trim() })
      setPhaseName('')
      reloadDetail()
    })
  }

  async function submitPlan() {
    if (!selectedId || !planTitle.trim()) return
    const tasks = planTasks
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((title) => ({ title }))
    await run(async () => {
      await proposePlan(selectedId, { title: planTitle.trim(), tasks })
      setPlanTitle('')
      setPlanTasks('')
      reloadDetail()
    })
  }

  async function adoptPlan(revisionId: string) {
    if (!selectedId) return
    await run(async () => {
      await acceptPlan(selectedId, revisionId)
      await loadGoals()
      reloadDetail()
    })
  }

  async function moveTask(taskId: string, status: TaskStatus) {
    if (!selectedId) return
    await run(async () => {
      await updatePlanTask(selectedId, taskId, { status })
      reloadDetail()
    })
  }

  async function checkBudget() {
    await run(async () => {
      setBudgetResult(
        await getBudgetConflicts(availableMinutes.trim() ? Number(availableMinutes) : null),
      )
    })
  }

  // 从 URL 派生详情：URL 里的 goalId 与已加载记录不一致，就没有详情可展示
  // （绝不把上一个目标的详情当成本目标的）。
  const detail = selectedId && loadedGoal?.goalId === selectedId ? loadedGoal.detail : null
  const goalProgress =
    selectedId && progressRecord?.goalId === selectedId ? progressRecord.progress : null
  const detailError =
    selectedId && goalFailure?.goalId === selectedId && goalFailure.token === detailToken
      ? goalFailure.message
      : ''
  const detailLoading = Boolean(selectedId) && !detail && !detailError

  // 完成条件编辑态只对当前详情生效：换目标时旧草稿/旧公告不会跟过来。
  const openCriteriaEditor =
    detail && criteriaEditor?.goalId === detail.id ? criteriaEditor : null
  const criteriaWriteState =
    detail && criteriaState?.goalId === detail.id ? criteriaState : null
  const criteriaSuccess =
    detail && criteriaNotice?.goalId === detail.id ? criteriaNotice.text : ''

  const proposals = detail?.planRevisions.filter((revision) => revision.status === 'proposal') ?? []
  const goalStatus = detail?.lifecycleStatus
  // 详情区域展示的截止信息也只经 `lib/local-date` 计算。
  const selectedDeadline = describeLocalDeadline(detail?.intent?.deadline, clock.todayLocalDate)
  return (
    /*
     * `section` 而不是 `main`：landmark 只有外壳那一个（`AppShell` 的 `#main-content`，
     * 也是 skip-link 的落点），页面再开 `main` 会让屏幕阅读器看到两个「主内容」。
     *
     * 也不要自带页面内边距/宽度上限：外壳已经给了 `px-4 lg:px-6 xl:px-8`，
     * 先前这里的 `mx-auto max-w-5xl p-6` 在 1200px 默认窗口下既没真正限宽（可用宽 <
     * 1024），又叠出了第二层左右内边距，白丢 48px 内容宽。
     */
    <section
      className="w-full max-w-4xl min-w-0 space-y-6 text-[var(--ink)] [overflow-wrap:anywhere]"
      data-goals-page-status="ready"
      data-goal-detail-status={detail ? 'ready' : detailError ? 'error' : detailLoading ? 'loading' : 'none'}
      data-goal-lifecycle-status={goalStatus ?? 'unspecified'}
    >
      <PageHeader
        title="目标与计划"
        description="可以先定方向，不强制先上传资料或拆解任务；计划采纳后才会生效。"
      />

      {error ? <p role="alert" className="text-[var(--error-text)]">{error}</p> : null}
      {lifecycleNotice ? (
        <p
          role="status"
          data-testid="goal-lifecycle-notice"
          className="text-sm font-medium text-[var(--primary)]"
        >
          {lifecycleNotice}
        </p>
      ) : null}
      {reconfirmSuccess ? (
        <p role="status" className="text-sm text-[var(--primary)]">
          {reconfirmSuccess}
        </p>
      ) : null}

      <section aria-labelledby="create-goal-heading" className={`${SURFACE_SECTION} space-y-3 p-4`}>
        <h2 id="create-goal-heading" className={CARD_TITLE}>新建目标</h2>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-sm">
            <span>名称</span>
            <Input
              ref={nameInputRef}
              value={name}
              disabled={creating}
              onChange={createField(setName)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>简称（可选，等权展示）</span>
            <Input value={shortName} disabled={creating} onChange={createField(setShortName)} />
          </label>
          <label className="space-y-1 text-sm">
            <span>目标类型</span>
            <select
              className="min-h-10 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] px-3 text-sm"
              value={goalKind}
              disabled={creating}
              onChange={createField<HTMLSelectElement>((value) => setGoalKind(value as GoalKind))}
            >
              {Object.entries(GOAL_KIND_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-sm">
            <span>截止日期（可选，YYYY-MM-DD）</span>
            <Input
              value={deadline}
              placeholder="开放学习可以留空"
              disabled={creating}
              onChange={createField(setDeadline)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>周预算（分钟，可选）</span>
            <Input
              value={weeklyBudget}
              inputMode="numeric"
              disabled={creating}
              onChange={createField(setWeeklyBudget)}
            />
          </label>
          <label className="space-y-1 text-sm">
            <span>完成标准（可选）</span>
            <Input
              value={completionCriteria}
              disabled={creating}
              onChange={createField(setCompletionCriteria)}
            />
          </label>
        </div>
        <div
          className={`${SURFACE_BLOCK} space-y-2 p-3 text-sm`}
          data-testid="create-goal-evidence"
          data-evidence-candidates-status={candidateState.status}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-medium">关联已有练习记录（可选）</span>
            <Button
              type="button"
              variant="secondary"
              disabled={creating || candidateState.status === 'loading'}
              onClick={() => void loadCandidateVersions()}
            >
              {candidateState.status === 'ready' ? '重新读取练习记录' : '选择已有练习记录'}
            </Button>
          </div>
          <p className="text-[var(--secondary)]">
            只列出已关联资料且可核验的练习记录。关联后会在目标证据中显示；不关联也可以保存目标。
          </p>
          {candidateState.status === 'loading' ? (
            <p role="status">正在读取可关联的练习记录…</p>
          ) : null}
          {candidateState.status === 'error' ? (
            <p role="alert">{candidateState.error ?? '练习记录读取失败。'}</p>
          ) : null}
          {candidateState.status === 'ready' && candidateState.candidates.length === 0 ? (
            <p>还没有可关联的练习记录：先完成一次关联资料的练习或核验。</p>
          ) : null}
          {candidateState.status === 'ready' && candidateState.candidates.length > 0 ? (
            <>
              <EvidenceCandidateList
                candidates={candidateState.candidates}
                selected={createEvidence}
                disabled={creating}
                onToggle={toggleCreateEvidence}
              />
              <p className="text-[var(--secondary)]">已选 {createEvidence.length} 项</p>
            </>
          ) : null}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button
            variant="primary"
            type="button"
            disabled={busy || creating || !name.trim()}
            onClick={() => void submitCreate()}
          >
            保存目标
          </Button>
          {/* 提交进行中禁用：既不重复提交，也不在写请求飞行时清空表单。 */}
          <Button
            type="button"
            variant="secondary"
            disabled={busy || creating || createFormPristine}
            onClick={cancelCreate}
          >
            取消
          </Button>
        </div>
      </section>

      <section aria-labelledby="goal-list-heading" className="space-y-3">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 id="goal-list-heading" className={CARD_TITLE}>全部目标</h2>
          {selectedId ? (
            <Link
              to={GOALS_PATH}
              className="text-sm font-medium text-[var(--primary)] underline-offset-4 hover:underline"
            >
              返回目标列表
            </Link>
          ) : null}
        </div>
        {listStatus === 'error' ? (
          <p className="text-sm text-[var(--error-text)]">
            目标列表读取失败；这不代表没有目标。
          </p>
        ) : null}
        {listStatus === 'ready' && goals.length === 0 ? (
          <div className={`${SURFACE_SECTION} p-5 text-sm text-[var(--secondary)]`} data-goals-status="empty">
            还没有目标。可在上方新建第一个学习目标。
          </div>
        ) : null}
        <ul className="space-y-3" data-goals-status={listStatus === 'ready' ? (goals.length ? 'ready' : 'empty') : listStatus}>
          {goals.map((goal) => (
            <GoalCard
              key={goal.id}
              goal={goal}
              selected={goal.id === (selectedId ?? lastViewedId)}
              busy={busy}
              todayLocalDate={clock.todayLocalDate}
              onSelect={selectGoal}
              onReconfirm={(goalId) => void reconfirmCompletion(goalId)}
              reconfirmPending={reconfirmState?.goalId === goal.id && isWritePending(reconfirmState)}
              reconfirmError={
                reconfirmState?.goalId === goal.id ? writeErrorOf(reconfirmState) : null
              }
              onChangeLifecycle={(goalId, status) => {
                if (goalId === selectedId) {
                  void changeLifecycle(status)
                  return
                }
                void run(async () => {
                  const written = await changeGoalLifecycle(goalId, { status })
                  await loadGoals()
                  announceLifecycle(written)
                })
              }}
            />
          ))}
        </ul>
      </section>

      {selectedId ? (
        <section
          aria-label="目标详情读取状态"
          className="space-y-3"
          data-goal-detail-read-status={detailError ? 'error' : detailLoading ? 'loading' : 'ready'}
        >
          {detailLoading ? <p role="status">正在读取目标…</p> : null}
          {detailError ? (
            <div role="alert" className={`${SURFACE_BLOCK} space-y-2 p-4`}>
              <h2 className={CARD_TITLE} data-goal-detail-error-status="detail_unreadable">无法打开这个目标</h2>
              <p className="text-sm text-[var(--error-text)]">{detailError}</p>
              <p className="text-sm text-[var(--secondary)]">
                目标 {selectedId} 暂时读不到；这里不会自动跳到另一个目标。
              </p>
              <Button asChild variant="secondary">
                <Link to={GOALS_PATH}>返回目标列表</Link>
              </Button>
            </div>
          ) : null}
        </section>
      ) : null}

      {detail ? (
        <section aria-labelledby="goal-detail-heading" className={`${SURFACE_SECTION} space-y-4 p-4`}>
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="goal-detail-heading" className={CARD_TITLE}>
              {detail.intent?.name ?? '尚未命名的目标'}
            </h2>
            {detail.intent?.shortName ? (
              <Badge variant="secondary">{detail.intent.shortName}</Badge>
            ) : null}
            {detail.intent ? (
              <Badge variant="outline">{GOAL_KIND_LABELS[detail.intent.goalKind]}</Badge>
            ) : null}
            <span
              className="text-sm text-[var(--secondary)]"
              data-testid="goal-detail-status"
              data-lifecycle-status={goalStatus ?? 'unspecified'}
            >
              {goalStatus === 'unspecified' || !goalStatus
                ? '状态未知'
                : LIFECYCLE_LABELS[goalStatus]}
            </span>
            {detail.intent?.deadline ? (
              <span
                className="text-sm text-[var(--secondary)]"
                data-deadline-status={selectedDeadline.status}
              >
                截止 {detail.intent.deadline}（{selectedDeadline.label}）
              </span>
            ) : null}
          </div>

          {/*
           * 目标所有者在这一屏要的四件事：目标内容、可观察进度、下一步行动、
           * 完成条件（B1）。数字只用投影里的真实计数，完成后状态变化由页面上方的
           * 公告与这里的生命周期说明同时表达。
           */}
          <div className="grid gap-3 md:grid-cols-2" data-testid="goal-detail-summary">
            <div className={`${SURFACE_BLOCK} space-y-1 p-3 text-sm`}>
              <h3 className={SUBSECTION_TITLE}>目标内容</h3>
              <p>{detail.intent?.description?.trim() || '尚未填写描述。'}</p>
              <p className="text-[var(--secondary)]">
                类型 {detail.intent ? GOAL_KIND_LABELS[detail.intent.goalKind] : '尚未建立'} · 截止{' '}
                {detail.intent?.deadline ?? '未设'} · 周预算{' '}
                {detail.intent?.weeklyBudgetMinutes == null
                  ? '未设'
                  : `${detail.intent.weeklyBudgetMinutes} 分钟`}
              </p>
            </div>

            <div
              className={`${SURFACE_BLOCK} space-y-1 p-3 text-sm`}
              data-testid="goal-completion-criteria"
              data-criteria-status={detail.intent?.completionCriteria?.trim() ? 'set' : 'unset'}
              data-criteria-editor={openCriteriaEditor ? 'open' : 'closed'}
              data-criteria-intent-version={detail.intent?.versionNo ?? 'unknown'}
              data-criteria-write-status={criteriaWriteStatus(criteriaWriteState)}
            >
              <div className="flex flex-wrap items-start justify-between gap-2">
                <h3 className={SUBSECTION_TITLE}>完成条件</h3>
                {!openCriteriaEditor && detail.intent ? (
                  <Button
                    type="button"
                    variant="ghost"
                    onClick={() => beginCriteriaEdit(detail)}
                  >
                    编辑
                  </Button>
                ) : null}
              </div>
              {openCriteriaEditor ? (
                <form
                  className="space-y-2"
                  onSubmit={(event) => {
                    event.preventDefault()
                    void saveCompletionCriteria(detail)
                  }}
                >
                  <label className="block space-y-1 text-xs text-[var(--secondary)]">
                    <span>完成条件</span>
                    <textarea
                      data-testid="goal-completion-criteria-input"
                      rows={3}
                      value={openCriteriaEditor.draft}
                      disabled={isWritePending(criteriaWriteState)}
                      onChange={(event) =>
                        setCriteriaEditor({ goalId: detail.id, draft: event.target.value })
                      }
                      className="w-full rounded-lg border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-sm text-[var(--ink)]"
                    />
                  </label>
                  <p className="text-xs leading-5 text-[var(--secondary)]">
                    写清楚三件事：范围（哪些内容）/ 可观察行为（能做什么）/ 谁判定（你自己核对）。
                    反例「掌握某某」不可核对，写进去只会得到一条永远无法确认的条件。
                  </p>
                  <p className="text-xs leading-5 text-[var(--secondary)]">
                    保存会记录为新的目标设定（当前第 {detail.intent?.versionNo ?? '未知'} 版）；
                    之前的确认会因此失效，需要重新确认。
                  </p>
                  <div className="flex flex-wrap gap-2">
                    {/* 409 之后只剩两个显式选择：旧版本号重发只会再 409 一次。 */}
                    {criteriaWriteState?.phase === 'conflict' ? null : (
                      <Button
                        variant="primary"
                        type="submit"
                        disabled={isWritePending(criteriaWriteState)}
                      >
                        保存完成条件
                      </Button>
                    )}
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={isWritePending(criteriaWriteState)}
                      onClick={cancelCriteriaEdit}
                    >
                      取消
                    </Button>
                    {criteriaWriteState?.phase === 'conflict' ? (
                      <>
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={isWritePending(criteriaWriteState)}
                          onClick={() => void readLatestCriteria(detail.id)}
                        >
                          读取最新版本
                        </Button>
                        <Button
                          type="button"
                          variant="secondary"
                          disabled={isWritePending(criteriaWriteState)}
                          onClick={() => void retryCriteriaChange(detail.id)}
                        >
                          保留我的修改重试
                        </Button>
                      </>
                    ) : null}
                  </div>
                  {isWritePending(criteriaWriteState) ? (
                    <p role="status" className="text-xs text-[var(--secondary)]">
                      正在保存，请稍候。
                    </p>
                  ) : null}
                  {writeErrorOf(criteriaWriteState) ? (
                    <p
                      role="alert"
                      data-testid="goal-completion-criteria-error"
                      className="text-sm text-[var(--error-text)]"
                    >
                      {writeErrorOf(criteriaWriteState)}
                    </p>
                  ) : null}
                </form>
              ) : (
                <p>
                  {detail.intent?.completionCriteria?.trim() || '尚未设置完成标准。'}
                </p>
              )}
              <CompletionConfirmationNotice
                confirmation={detail.completionConfirmation}
                onReconfirm={() => void reconfirmCompletion(detail.id)}
                pending={reconfirmState?.goalId === detail.id && isWritePending(reconfirmState)}
                error={reconfirmState?.goalId === detail.id ? writeErrorOf(reconfirmState) : null}
              />
              {criteriaSuccess ? (
                <p
                  role="status"
                  aria-live="polite"
                  data-testid="goal-completion-criteria-notice"
                  data-criteria-notice-status="appended"
                  className="text-sm font-medium text-[var(--primary)]"
                >
                  {criteriaSuccess}
                </p>
              ) : null}
            </div>

            <div
              className={`${SURFACE_BLOCK} space-y-1 p-3 text-sm`}
              data-testid="goal-progress-summary"
              data-progress-status={goalProgress ? 'ready' : detailError ? 'error' : 'loading'}
              data-progress-task-completion={
                goalProgress
                  ? goalProgress.progress.taskCompletion.planRevisionNo === null
                    ? 'no_plan'
                    : `${goalProgress.progress.taskCompletion.byStatus.done ?? 0}/${goalProgress.progress.taskCompletion.tasks}`
                  : 'unknown'
              }
            >
              <h3 className={SUBSECTION_TITLE}>可观察进度</h3>
              <ul className="space-y-0.5">
                {observableProgressLines(goalProgress).map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              <p className="text-[var(--secondary)]">
                只列真实计数：完成任务不等于达成目标，也不合成百分比。
              </p>
            </div>

            <div
              className={`${SURFACE_BLOCK} space-y-2 p-3 text-sm`}
              data-testid="goal-evidence-panel"
              data-evidence-status={goalProgress?.progress.evidenceConclusion.status ?? 'unknown'}
              data-evidence-goal-version-id={
                goalProgress?.progress.evidenceConclusion.goalVersionId ?? 'none'
              }
              data-evidence-goal-version-no={
                goalProgress?.progress.evidenceConclusion.goalVersionNo ?? 'none'
              }
            >
              <h3 className={SUBSECTION_TITLE}>练习证据</h3>
              <ul className="space-y-0.5">
                {evidenceLines(goalProgress).map((line) => (
                  <li key={line.key} data-objective-version-id={line.objectiveVersionId}>
                    {line.text}
                  </li>
                ))}
              </ul>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  variant="secondary"
                  disabled={busy || candidateState.status === 'loading'}
                  onClick={() => void loadCandidateVersions()}
                >
                  {candidateState.status === 'ready'
                    ? '重新读取练习记录'
                    : '选择已有练习记录'}
                </Button>
                {candidateState.status === 'ready' && candidateState.candidates.length > 0 ? (
                  <Button
                    type="button"
                    variant="primary"
                    disabled={busy || detailEvidence.length === 0}
                    onClick={() => void linkSelectedEvidence(detail.id)}
                  >
                    关联所选记录（{detailEvidence.length}）
                  </Button>
                ) : null}
              </div>
              {candidateState.status === 'loading' ? (
                <p role="status">正在读取可关联的练习记录…</p>
              ) : null}
              {candidateState.status === 'error' ? (
                <p role="alert">{candidateState.error ?? '练习记录读取失败。'}</p>
              ) : null}
              {candidateState.status === 'ready' && candidateState.candidates.length === 0 ? (
                <p>还没有可关联的练习记录：先完成一次关联资料的练习或核验。</p>
              ) : null}
              {candidateState.status === 'ready' && candidateState.candidates.length > 0 ? (
                <EvidenceCandidateList
                  candidates={candidateState.candidates}
                  selected={detailEvidence}
                  disabled={busy}
                  onToggle={toggleDetailEvidence}
                />
              ) : null}
            </div>

            <div
              className={`${SURFACE_BLOCK} space-y-1 p-3 text-sm`}
              data-testid="goal-next-actions"
            >
              <h3 className={SUBSECTION_TITLE}>下一步</h3>
              <ul className="space-y-0.5">
                {nextActionLines(detail).map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </div>
          </div>

          {detail.strictModel.capabilityModel === 'not_established' ? (
            <p className="text-sm text-[var(--secondary)]">
              尚未关联可核验的练习记录，学习和计划仍可正常进行。
            </p>
          ) : null}

          <div className="space-y-1">
            <h3 className={SUBSECTION_TITLE}>目标设定记录</h3>
            <ol className="space-y-1 text-sm">
              {detail.intentVersions.map((intent) => (
                <li key={intent.id}>
                  第 {intent.versionNo} 版 · 截止{' '}
                  {intent.deadline
                    ? `${intent.deadline}（${describeLocalDeadline(intent.deadline, clock.todayLocalDate).label}）`
                    : '未设'}{' '}
                  · 周预算{' '}
                  {intent.weeklyBudgetMinutes === null ? '未设' : `${intent.weeklyBudgetMinutes} 分钟`} ·
                  完成标准 {intent.completionCriteria ?? '未设'}
                </li>
              ))}
            </ol>
          </div>

          <div className="space-y-1">
            <h3 className={SUBSECTION_TITLE}>能力维度</h3>
            {detail.capabilities.length === 0 ? (
              <p className="text-sm text-[var(--secondary)]">尚未定义能力维度。</p>
            ) : (
              <ul className="flex flex-wrap gap-2">
                {detail.capabilities.map((capability) => (
                  <li key={capability.id}>
                    <Badge variant="outline">{capability.name}</Badge>
                  </li>
                ))}
              </ul>
            )}
            <div className="flex gap-2">
              <Input
                aria-label="能力维度名称"
                value={capabilityName}
                onChange={(event) => setCapabilityName(event.target.value)}
              />
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !capabilityName.trim()}
                onClick={() => void addCapability()}
              >
                添加能力维度
              </Button>
            </div>
          </div>

          <div className="space-y-1">
            <h3 className={SUBSECTION_TITLE}>阶段</h3>
            {detail.phases.length === 0 ? (
              <p className="text-sm text-[var(--secondary)]">尚未划分阶段。</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {detail.phases.map((phase) => (
                  <li key={phase.id}>
                    {phase.name} · {phase.startOn ?? '未设开始'} → {phase.endOn ?? '未设结束'}
                  </li>
                ))}
              </ul>
            )}
            <div className="flex gap-2">
              <Input
                aria-label="阶段名称"
                value={phaseName}
                onChange={(event) => setPhaseName(event.target.value)}
              />
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !phaseName.trim()}
                onClick={() => void addPhase()}
              >
                添加阶段
              </Button>
            </div>
          </div>

          <div className="space-y-2" data-plan-status={detail.plan ? 'present' : 'empty'}>
            <h3 className={SUBSECTION_TITLE}>当前计划</h3>
            {detail.plan ? (
              <>
                <p className="text-sm">
                  第 {detail.plan.revisionNo} 版 · {detail.plan.title}
                </p>
                <ul className="space-y-2">
                  {detail.plan.tasks.map((task) => (
                    <li key={task.id} className={`${SURFACE_BLOCK} p-3`} data-task-status={task.status}>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-medium">{task.title}</span>
                        <span className="text-sm text-[var(--secondary)]">
                          {TASK_STATUS_LABELS[task.status]}
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-2">
                        {task.status === 'todo' || task.status === 'in_progress' ? (
                          <>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'in_progress')}
                            >
                              开始
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'done')}
                            >
                              完成
                            </Button>
                            <Button
                              type="button"
                              variant="secondary"
                              disabled={busy}
                              onClick={() => void moveTask(task.id, 'skipped')}
                            >
                              跳过
                            </Button>
                          </>
                        ) : null}
                      </div>
                    </li>
                  ))}
                </ul>
                <p className="text-sm text-[var(--secondary)]">
                  完成任务不会改变目标状态，也不构成能力结论。
                </p>
              </>
            ) : (
              <p className="text-sm text-[var(--secondary)]">尚无已采纳的计划。</p>
            )}

            <div className={`${SURFACE_BLOCK} space-y-2 p-3`}>
              <label className="block space-y-1 text-sm">
                <span>计划建议标题</span>
                <Input value={planTitle} onChange={(event) => setPlanTitle(event.target.value)} />
              </label>
              <label className="block space-y-1 text-sm">
                <span>任务（每行一个）</span>
                <textarea
                  className="min-h-20 w-full rounded-md border border-[var(--border)] bg-[var(--panel-bg)] p-2 text-sm"
                  value={planTasks}
                  onChange={(event) => setPlanTasks(event.target.value)}
                />
              </label>
              <Button
                type="button"
                variant="secondary"
                disabled={busy || !planTitle.trim()}
                onClick={() => void submitPlan()}
              >
                保存计划建议
              </Button>
            </div>

            {proposals.length > 0 ? (
              <div className="space-y-2">
                <h4 className="font-semibold">待采纳的计划建议</h4>
                <ul className="space-y-2">
                  {proposals.map((proposal) => (
                    <li key={proposal.id} className="flex flex-wrap items-center gap-2">
                      <span>{proposal.title}</span>
                      <Button
                        variant="primary"
                        type="button"
                        disabled={busy}
                        onClick={() => void adoptPlan(proposal.id)}
                      >
                        采纳为当前计划
                      </Button>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </section>
      ) : null}

      {/* 四类进度分开的完整面板放在目标之后：先看目标本身，再看投影细节。 */}
      {goalProgress && detail ? <ProgressPanel projection={goalProgress} /> : null}

      {/* 预算检查是跨目标的辅助工具，放在目标本身之后，不抢占首屏。 */}
      <section aria-labelledby="budget-check-heading" className={`${SURFACE_SECTION} space-y-2 p-4`}>
        <h2 id="budget-check-heading" className={CARD_TITLE}>
          多目标预算检查
        </h2>
        <div className="flex flex-wrap items-end gap-2">
          <label className="space-y-1 text-sm">
            <span>每周可用时间（分钟，可留空）</span>
            <Input
              aria-label="每周可用时间（分钟）"
              inputMode="numeric"
              value={availableMinutes}
              onChange={(event) => setAvailableMinutes(event.target.value)}
            />
          </label>
          <Button type="button" variant="secondary" disabled={busy} onClick={() => void checkBudget()}>
            检查冲突
          </Button>
        </div>
        {budgetResult ? <BudgetConflictPanel result={budgetResult} /> : null}
      </section>

      <ExternalLearningForm
        onSaved={() => {
          if (!selectedId) return
          void run(async () => {
            reloadDetail()
          })
        }}
      />
    </section>
  )
}

function messageOf(reason: unknown): string {
  return reason instanceof Error ? reason.message : '操作失败'
}

/**
 * 重新确认的失败文案：409 / 404 用页面能解释的句子，422 原样转述后端文案，
 * 其它（网络、5xx）说失败但不说成功。
 */
function reconfirmErrorMessage(reason: unknown): string {
  if (reason instanceof GoalApiError) {
    if (reason.status === 404 || reason.code === 'RESOURCE_NOT_FOUND') {
      return '目标不存在，可能已被删除。'
    }
    // 422 的前提（不是 completed / 没有完成条件版本）只有后端说得准。
    return reason.message
  }
  return reason instanceof Error && reason.message
    ? `重新确认失败：${reason.message}`
    : '重新确认失败，请稍后重试。'
}
