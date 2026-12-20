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
 */

import { isEvidenceRecoveryV1Enabled } from '@/lib/evidence-recovery-flag'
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

function dueReviewActions(facts: NowPlanFacts): NowPlanAction[] {
  return facts.dueReviews.slice(0, DUE_REVIEW_MAX_ACTIONS).map((review, index) => ({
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
  if (!isEvidenceRecoveryV1Enabled()) return null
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
 * 把事实排成一个 30 分钟以内的计划。
 *
 * 顺序就是优先级：到期复查（服务端排的）→ 有下一步的线程 → 今天的手动复查，
 * 最后才是收尾。一个候选清单、一个循环同时执行「动作上限」与「时间预算」，
 * 收尾动作不能绕过上限：只要有一件真实事项，收尾才参与排序；一件都没有时给一个
 * 开始入口，不虚构清单。
 */
export function buildNowPlan(facts: NowPlanFacts): NowPlan {
  const candidates: NowPlanAction[] = [
    ...dueReviewActions(facts),
    continueThreadAction(facts),
    todayCheckAction(facts),
  ].filter((action): action is NowPlanAction => action !== null)

  if (candidates.length === 0) {
    const action = onboardingAction()
    return { actions: [action], totalMinutes: action.minutes }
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

  return { actions, totalMinutes: minutes }
}
