import { Badge } from '@/components/ui/badge'
import { SURFACE_SECTION } from '@/components/ui/surface'
import type { BudgetConflictResult } from '@/lib/clients/goals'

const STATUS_LABELS: Record<BudgetConflictResult['status'], string> = {
  conflict: '预算冲突',
  no_conflict: '预算可容纳',
  unknown_available_time: '未知每周可用时间',
  no_budgeted_goals: '还没有设置周预算的目标',
}

/**
 * Budget conflicts are shown with the numbers that caused them and with
 * suggestions. Nothing here changes a deadline: the payload says
 * `deadlinesUnchanged: true` and this component only lists proposals.
 */
export function BudgetConflictPanel({ result }: { result: BudgetConflictResult }) {
  return (
    <section
      aria-labelledby="budget-conflict-heading"
      className={`${SURFACE_SECTION} space-y-2 p-4`}
      data-budget-status={result.status}
      data-budget-committed={result.committedWeeklyMinutes}
      data-budget-available={result.availableWeeklyMinutes ?? 'unknown'}
      data-budget-headroom={result.headroomMinutes ?? 'unknown'}
      data-budget-deadlines-unchanged={String(result.deadlinesUnchanged)}
      data-budget-conflicts={result.conflicts.length}
      data-budget-suggestions={result.suggestions.length}
    >
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="budget-conflict-heading" className="text-lg font-semibold">
          周预算与多目标冲突
        </h2>
        <Badge variant="outline">{STATUS_LABELS[result.status]}</Badge>
        <Badge variant="secondary">只读</Badge>
      </div>
      <p className="text-sm">
        已承诺每周 {result.committedWeeklyMinutes} 分钟
        {result.availableWeeklyMinutes === null
          ? ' · 尚未提供每周可用时间'
          : ` · 可用 ${result.availableWeeklyMinutes} 分钟`}
        {typeof result.headroomMinutes === 'number'
          ? result.headroomMinutes >= 0
            ? ` · 余量 ${result.headroomMinutes} 分钟`
            : ` · 超出 ${Math.abs(result.headroomMinutes)} 分钟`
          : ''}
      </p>

      {result.conflicts.map((conflict) => (
        <p key={conflict.code} role="status" aria-live="polite" className="text-sm" data-budget-conflict-code={conflict.code}>
          {conflict.detail}
        </p>
      ))}

      {result.suggestions.some((suggestion) => suggestion.message.trim() !== '') ? (
        <>
          <h3 className="font-medium">可调整建议（不会自动修改）</h3>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {result.suggestions
              .filter((suggestion) => suggestion.message.trim() !== '')
              .map((suggestion, index) => (
              <li
                key={`${suggestion.code}-${suggestion.goalId ?? index}`}
                data-budget-suggestion-code={suggestion.code}
                data-budget-suggestion-from={suggestion.fromMinutes ?? 'unknown'}
                data-budget-suggestion-to={suggestion.toMinutes ?? 'unknown'}
              >
                {suggestion.message}
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <p className="text-sm text-[var(--secondary)]">
        所有目标截止日期保持不变（{result.deadlinesUnchanged ? '未修改' : '异常'}）。
      </p>
    </section>
  )
}
