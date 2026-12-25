/**
 * 「现在」的 30 分钟计划：把今天真实存在的学习事项排成一次 30 分钟内做得完的动作。
 *
 * 边界（`docs/ARCHITECTURE_CONTRACT.md` §2.2、§5）：
 * - **纯派生，不是事实源**。到期卡、今天的手动复查、线程的下一步都归各自的后端
 *   所有者；这里只按固定优先级把它们装进 30 分钟，不写库、不发请求、不编造事项。
 * - **没有事实就不排任务，也不凑数**。动作个数由真实事项与 30 分钟预算决定（1–4 个），
 *   没有「最少几个」的下限：事项不够时给出真实数量，而不是为了「看起来像计划」
 *   虚构第二、第三件事。
 * - 动作的时长与上限只在这里声明一次，页面不再各写一份数字。
 * - **优先级不是这里定的**。到期卡的先后由后端只读选择投影
 *   （`study_selection_service.read_study_selection`）排好：它已经按 `choice`
 *   把队列重排过（#1183）。本模块照抄它给的卡片顺序，不重算一套优先级；
 *   `mode` / `choice` / `reasonCodes` 只用来解释「为什么这张卡先」，`status` 为
 *   `unknown` 时不声称任何人优先。
 */

import type {
  StudyActivityKind,
  StudySelectionMode,
  StudySelectionStatus,
} from '@/lib/clients/release'
import { dueReviewPath, studyThreadPath } from '@/lib/routes'

/** 一天一次坐下学习的时间预算。 */
export const NOW_PLAN_BUDGET_MINUTES = 30
/**
 * 动作数量的防御性上限，不是常态约束。
 *
 * 当前真实事项候选最多 4 个：到期复查最多 2 个（各 6 分钟）+ 继续线程（10 分钟）+
 * 今天的手动复查（6 分钟），合计最多 28 分钟。加上收尾也只有 5 项进循环，而 28+5=33
 * 已经超过 30 分钟预算，先在预算处 break，所以 NOW_PLAN_MAX_ACTIONS=5 在现有候选下
 * 永远不会生效（4 个候选就够不到 5）；这个上限只防以后新增候选时把「一次坐下」变成清单。
 */
export const NOW_PLAN_MAX_ACTIONS = 5

export type NowPlanActionKind =
  | 'due-review'
  | 'today-check'
  | 'continue-thread'
  | 'wrap-up'
  | 'onboarding'

export type NowPlanAction = {
  id: string
  kind: NowPlanActionKind
  title: string
  detail: string
  minutes: number
  /** 点击后打开的目标路径。 */
  to: string
}

export type NowPlan = {
  actions: NowPlanAction[]
  totalMinutes: number
  /**
   * 动作顺序的依据（后端选择投影的 `mode` / `choice` / `reasonCodes` 翻译成的
   * 一句人话）。只有一个动作可以声称优先——也就是当它是到期复查时；没有依据、
   * 或首项不是到期卡时为 `null`，页面就不显示这一行。
   */
  selectionBasis: string | null
}

/**
 * 只读学习选择投影里计划需要的部分。
 *
 * `cardIds` 是**后端排好的顺序**（`items` 顺序 = `choice` 对应的活动类型优先），
 * 前端照抄它，不自己再写一份「哪种类型先做」的规则（§5）。
 */
export type NowPlanSelection = {
  status: StudySelectionStatus
  mode: StudySelectionMode
  choice: StudyActivityKind | null
  reasonCodes: readonly string[]
  cardIds: readonly string[]
}

/** 计划需要的事实，全部来自既有只读接口。 */
export type NowPlanFacts = {
  dueReviews: {
    cardId: string
    unitTitle: string
    dueAt: string | null
  }[]
  todayChecks: {
    scheduleId: string
    title: string | null
    threadId: string | null
  }[]
  threads: {
    id: string
    title: string | null
    problemStatement: string
    nextAction: string | null
  }[]
  /** 读不到选择投影时不传：计划就按各来源自己的顺序排，不编一个优先级。 */
  selection?: NowPlanSelection
}

const ACTIVITY_KIND_LABELS: Record<StudyActivityKind, string> = {
  training: '训练',
  retention: '保持',
  application: '应用',
}

const SELECTION_MODE_LABELS: Partial<Record<StudySelectionMode, string>> = {
  exam_sprint: '考试在 7 天内',
  backlog_recovery: '停了两周以上，先恢复',
  steady_state: '按现有队列顺序',
}

/**
 * 后端原因码 → 一句人话。**未知码直接丢弃**，不拿码本身当文案，也不猜它的意思。
 * 模式行已说清「考试临近」「停了两周以上」这类情况，同义码不再重复一句。
 */
const SELECTION_REASON_LABELS: Record<string, string> = {
  exam_deadline_also_imminent: '考试也临近',
  no_due_candidates: '今天没有到期卡',
  backlog_deferred_daily_limit: '受每日上限限制，其余延后',
  conservative_first_available: '没有保持型候选，先做能做的',
  goal_context_ambiguous: '有多个考试目标，没有替你选',
  goal_background_inactive: '目标已转为背景，不驱动选择',
}

const DUE_REVIEW_MINUTES = 6
const DUE_REVIEW_MAX_ACTIONS = 2
const TODAY_CHECK_MINUTES = 6
const CONTINUE_THREAD_MINUTES = 10
const WRAP_UP_MINUTES = 5

function threadTitle(thread: NowPlanFacts['threads'][number]): string {
  const title = (thread.title ?? '').trim()
  if (title) return title
  // 标题与问题陈述都可能为空：拼接前先落到非空串，避免出现「继续「」」这种空标题。
  const fromStatement = (thread.problemStatement ?? '').trim().split('\n')[0]?.slice(0, 40).trim() ?? ''
  return fromStatement || '学习线程'
}

function dueReviewActions(reviews: NowPlanFacts['dueReviews']): NowPlanAction[] {
  return reviews.slice(0, DUE_REVIEW_MAX_ACTIONS).map((review, index) => ({
    id: `due:${review.cardId}`,
    kind: 'due-review' as const,
    title: `复查「${review.unitTitle}」`,
    detail:
      index === 0
        ? '这张卡到期了。先凭记忆回答，再核对要点。'
        : '换一张到期卡，试试还能回忆起多少。',
    minutes: DUE_REVIEW_MINUTES,
    to: dueReviewPath(review.cardId),
  }))
}

function todayCheckAction(facts: NowPlanFacts): NowPlanAction | null {
  const check = facts.todayChecks[0]
  if (!check) return null
  return {
    id: `check:${check.scheduleId}`,
    kind: 'today-check',
    title: `今天的手动复查：${(check.title ?? '').trim() || '未命名复查'}`,
    detail: '回到上次的学习记录，试着重新回答。',
    minutes: TODAY_CHECK_MINUTES,
    to: check.threadId ? studyThreadPath(check.threadId) : '/threads',
  }
}

function continueThreadAction(facts: NowPlanFacts): NowPlanAction | null {
  const thread = facts.threads.find((candidate) => Boolean(candidate.nextAction?.trim()))
  if (thread?.nextAction) {
    return {
      id: `thread:${thread.id}`,
      kind: 'continue-thread',
      title: `继续「${threadTitle(thread)}」`,
      detail: thread.nextAction.trim(),
      minutes: CONTINUE_THREAD_MINUTES,
      to: studyThreadPath(thread.id),
    }
  }
  const fallback = facts.threads[0]
  if (!fallback) return null
  return {
    id: `thread:${fallback.id}`,
    kind: 'continue-thread',
    title: `继续「${threadTitle(fallback)}」`,
    detail: '从上次停留位置继续下一步。',
    minutes: CONTINUE_THREAD_MINUTES,
    to: studyThreadPath(fallback.id),
  }
}

function wrapUpAction(): NowPlanAction {
  return {
    id: 'wrap-up',
    kind: 'wrap-up',
    title: '用一句话记下今天学到的',
    detail: '写下这一句，下一次从这里接上。',
    minutes: WRAP_UP_MINUTES,
    to: '/notes',
  }
}

function onboardingAction(): NowPlanAction {
  return {
    id: 'onboarding',
    kind: 'onboarding',
    title: '打开一份资料或一个学习线程',
    detail: '今天还没有到期复查和待续线程，先选一份内容开始。',
    minutes: CONTINUE_THREAD_MINUTES,
    to: '/threads',
  }
}

/**
 * 按后端选择投影的卡片顺序重排到期卡。
 *
 * 只重排「怎么排」这件事的**结果**：`cardIds` 已经是 `choice` 优先的顺序，所以这里
 * 没有第二套优先级表。投影一份里没有的卡（多半是读窗口不同）保留原有相对顺序排在
 * 后面，不丢事实。
 */
function orderedDueReviews(facts: NowPlanFacts): NowPlanFacts['dueReviews'] {
  const cardIds = facts.selection?.status === 'known' ? facts.selection.cardIds : []
  if (cardIds.length === 0) return facts.dueReviews
  const rank = new Map(cardIds.map((cardId, index) => [cardId, index]))
  const unknownRank = cardIds.length
  return facts.dueReviews
    .map((review, index) => ({
      review,
      index,
      rank: rank.get(review.cardId) ?? unknownRank,
    }))
    .sort((left, right) => left.rank - right.rank || left.index - right.index)
    .map((entry) => entry.review)
}

/** 选择投影的解释行；没有依据（`unknown`）时返回 `null`，不硬凑一句话。 */
function selectionBasisLine(selection: NowPlanFacts['selection']): string | null {
  if (!selection || selection.status !== 'known') return null
  const parts: string[] = []
  const modeLabel = SELECTION_MODE_LABELS[selection.mode]
  if (modeLabel) parts.push(modeLabel)
  if (selection.choice) parts.push(`先做${ACTIVITY_KIND_LABELS[selection.choice]}`)
  for (const code of selection.reasonCodes) {
    const label = SELECTION_REASON_LABELS[code]
    if (label && !parts.includes(label)) parts.push(label)
  }
  return parts.length > 0 ? parts.join('；') : null
}

/**
 * 把事实排成一个 30 分钟以内的计划。
 *
 * 顺序就是优先级：到期复查（服务端排的）→ 有下一步的线程 → 今天的手动复查，
 * 最后才是收尾。到期复查之间的先后由后端选择投影给出（`orderedDueReviews`），
 * 本函数不重排它。一个候选清单、一个循环同时执行「动作上限」与「时间预算」，
 * 收尾动作不能绕过上限：只要有一件真实事项，收尾才参与排序；一件都没有时给一个
 * 开始入口，不虚构清单。
 */
export function buildNowPlan(facts: NowPlanFacts): NowPlan {
  const dueReviews = orderedDueReviews(facts)
  const candidates: NowPlanAction[] = [
    ...dueReviewActions(dueReviews),
    continueThreadAction(facts),
    todayCheckAction(facts),
  ].filter((action): action is NowPlanAction => action !== null)

  if (candidates.length === 0) {
    const action = onboardingAction()
    return { actions: [action], totalMinutes: action.minutes, selectionBasis: null }
  }

  const actions: NowPlanAction[] = []
  let minutes = 0
  for (const candidate of [...candidates, wrapUpAction()]) {
    // Real facts win over the closing action: the wrap-up is only added when it
    // still fits, never by dropping something that actually has a due date.
    if (actions.length >= NOW_PLAN_MAX_ACTIONS) break
    if (minutes + candidate.minutes > NOW_PLAN_BUDGET_MINUTES) break
    actions.push(candidate)
    minutes += candidate.minutes
  }

  // 依据只属于真的排在最前面的那张到期卡：换成线程或手动复查领先时，选择投影
  // 解释的不是这个动作，就不能贴在它身上。
  const leadsWithDueReview = actions[0]?.kind === 'due-review'
  return {
    actions,
    totalMinutes: minutes,
    selectionBasis: leadsWithDueReview ? selectionBasisLine(facts.selection) : null,
  }
}
