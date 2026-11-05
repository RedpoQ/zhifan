import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import {
  GOAL_KIND_LABELS,
  LIFECYCLE_LABELS,
  type GoalSummary,
  type LifecycleStatus,
} from '@/lib/clients/goals'

export type GoalCardProps = {
  goal: GoalSummary
  selected?: boolean
  busy?: boolean
  onSelect?: (goalId: string) => void
  onChangeLifecycle?: (goalId: string, status: LifecycleStatus) => void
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
}: GoalCardProps) {
  const lifecycle = goal.lifecycleStatus
  const canChange = lifecycle !== 'archived' && lifecycle !== 'unspecified'

  return (
    <li
      className={`rounded-xl border p-4 ${selected ? 'border-[var(--primary)]' : ''}`}
      data-goal-id={goal.id}
    >
      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          className="text-left text-lg font-semibold text-[var(--ink)] underline-offset-4 hover:underline"
          onClick={() => onSelect?.(goal.id)}
        >
          {goal.name ?? '尚未建立意图版本的目标'}
        </button>
        {goal.shortName ? <Badge variant="secondary">{goal.shortName}</Badge> : null}
        <Badge variant="outline">
          {goal.goalKind ? GOAL_KIND_LABELS[goal.goalKind] : '未知类型'}
        </Badge>
        <span className="text-sm text-[var(--muted-ink)]">
          {lifecycle === 'unspecified' ? '状态未知' : LIFECYCLE_LABELS[lifecycle]}
        </span>
      </div>
      <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1 text-sm text-[var(--muted-ink)]">
        <div className="flex gap-1">
          <dt>截止</dt>
          <dd>{goal.deadline ?? '未设（开放学习无需截止日期）'}</dd>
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
