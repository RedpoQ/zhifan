import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { SURFACE_BLOCK } from '@/components/ui/surface'
import {
  GOAL_KIND_LABELS,
  LIFECYCLE_LABELS,
  type GoalSummary,
  type LifecycleStatus,
} from '@/lib/clients/goals'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
import { CompletionConfirmationNotice } from './CompletionConfirmationNotice'

export type GoalCardProps = {
  goal: GoalSummary
  selected?: boolean
  busy?: boolean
  onSelect?: (goalId: string) => void
  onChangeLifecycle?: (goalId: string, status: LifecycleStatus) => void
  /**
   * 重新确认完成条件。页面拥有请求与状态；卡片只把它转交给确认区，省略时
   * 不提供该动作。
   */
  onReconfirm?: (goalId: string) => void
  /** 该卡片的重新确认是否进行中（进行中禁用按钮，不并发）。 */
  reconfirmPending?: boolean
  /** 该卡片最近一次重新确认的失败原因。 */
  reconfirmError?: string | null
  /**
   * 今天（设备时区的日历日，`YYYY-MM-DD`）。省略时现读时钟；页面传入同一个
   * 值，保证同一屏里所有卡片的“今天”一致。
   */
  todayLocalDate?: string
}

const NEXT_STATUSES: LifecycleStatus[] = ['paused', 'completed', 'archived']

/**
 * One goal, one card: a plan-less, material-less goal gets exactly the same
 * weight as a goal with sealed versions (plan §5.1, W5-02).
 */
export function GoalCard({
  goal,
  selected = false,
  busy = false,
  onSelect,
  onChangeLifecycle,
  onReconfirm,
  reconfirmPending = false,
  reconfirmError = null,
  todayLocalDate,
}: GoalCardProps) {
  const lifecycle = goal.lifecycleStatus
  const canChange = lifecycle !== 'archived' && lifecycle !== 'unspecified'
  // 截止信息只经 `lib/local-date` 算：没有日期就是 not_set，不说“还剩 0 天”。
  const deadline = describeLocalDeadline(goal.deadline, todayLocalDate ?? readClock().todayLocalDate)

  return (
    <li
      className={`${SURFACE_BLOCK} p-4 ${selected ? 'border-[var(--primary)]' : ''}`}
      data-goal-id={goal.id}
      data-lifecycle-status={lifecycle}
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="text-left text-lg font-semibold text-[var(--ink)] underline-offset-4 hover:underline"
          aria-current={selected ? 'true' : undefined}
          onClick={() => onSelect?.(goal.id)}
        >
          {goal.name ?? '尚未建立意图版本的目标'}
        </button>
        {goal.shortName ? <Badge variant="secondary">{goal.shortName}</Badge> : null}
        <Badge variant="outline">
          {goal.goalKind ? GOAL_KIND_LABELS[goal.goalKind] : '未知类型'}
        </Badge>
        <span className="text-sm text-[var(--secondary)]">
          {lifecycle === 'unspecified' ? '状态未知' : LIFECYCLE_LABELS[lifecycle]}
        </span>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm text-[var(--secondary)]">
        <div className="flex gap-1">
          <dt>截止</dt>
          <dd data-deadline-status={deadline.status}>
            {goal.deadline
              ? `${goal.deadline}（${deadline.label}）`
              : '未设（开放学习无需截止日期）'}
          </dd>
        </div>
        <div className="flex gap-1">
          <dt>周预算</dt>
          <dd>
            {goal.weeklyBudgetMinutes === null
              ? '未设'
              : `每周 ${goal.weeklyBudgetMinutes} 分钟`}
          </dd>
        </div>
        <div className="flex gap-1">
          <dt>意图版本</dt>
          <dd>{goal.intentVersionNo === null ? '未建立' : `v${goal.intentVersionNo}`}</dd>
        </div>
        <div className="flex gap-1">
          <dt>当前计划</dt>
          <dd>{goal.planRevisionNo === null ? '尚无计划' : `第 ${goal.planRevisionNo} 版`}</dd>
        </div>
      </dl>
      {/* 完成确认是读取时算出来的三态；动作（如果有）由页面提供，卡片只转交。 */}
      <CompletionConfirmationNotice
        confirmation={goal.completionConfirmation}
        onReconfirm={onReconfirm ? () => onReconfirm(goal.id) : undefined}
        pending={reconfirmPending}
        error={reconfirmError}
      />
      {onChangeLifecycle && canChange ? (
        <div className="mt-3 flex flex-wrap gap-2">
          {NEXT_STATUSES.filter((status) => status !== lifecycle).map((status) => (
            <Button
              key={status}
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => onChangeLifecycle(goal.id, status)}
            >
              {status === 'archived' ? '归档' : status === 'paused' ? '暂停' : '标记完成'}
            </Button>
          ))}
          {lifecycle === 'paused' ? (
            <Button
              type="button"
              variant="secondary"
              disabled={busy}
              onClick={() => onChangeLifecycle(goal.id, 'active')}
            >
              继续
            </Button>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}
