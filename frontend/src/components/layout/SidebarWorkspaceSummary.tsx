import { Link } from 'react-router-dom'

import type { StudyThreadSummary } from '@/lib/clients/study-threads'
import { buildSidebarWorkspaceSummary } from '@/lib/study-thread/sidebar-workspace-summary'

export type SidebarWorkspaceSummaryProps = {
  threads: StudyThreadSummary[]
  onNavigate?: () => void
  limit?: number
}

export function SidebarWorkspaceSummary({
  threads,
  onNavigate,
  limit = 3,
}: SidebarWorkspaceSummaryProps) {
  const summaries = threads.slice(0, limit).map(buildSidebarWorkspaceSummary)
  if (summaries.length === 0) return null
  return (
    <section
      aria-label="继续学习"
      data-testid="sidebar-workspace-summary"
      className="mb-2 space-y-2"
    >
      <h2 className="px-2 text-xs font-semibold text-[var(--secondary)]">继续学习</h2>
      <ul className="space-y-2">
        {summaries.map((summary) => (
          <li key={summary.threadId}>
            <article
              data-testid={`workspace-summary-${summary.threadId}`}
              className="space-y-1 rounded-control border border-[var(--border-soft)] bg-[var(--surface-soft)] p-2 text-xs"
            >
              <h3 className="truncate font-semibold text-[var(--ink)]">
                {`学习空间：${summary.name}`}
              </h3>
              {summary.learningProblem && (
                <p
                  data-testid="workspace-summary-problem"
                  className="line-clamp-2 leading-snug text-[var(--secondary)]"
                >
                  {`学习问题：${summary.learningProblem}`}
                </p>
              )}
              {summary.objectiveSealed && (
                <p
                  data-testid="workspace-summary-objective"
                  className="leading-snug text-[var(--secondary)]"
                >
                  当前目标：已记录能力目标
                </p>
              )}
              <p
                data-testid="workspace-summary-status"
                className="line-clamp-3 leading-snug text-[var(--secondary)]"
              >
                {summary.status}
              </p>
              {summary.nextAction && (
                <p
                  data-testid="workspace-summary-next-action"
                  className="line-clamp-2 leading-snug text-[var(--secondary)]"
                >
                  {`下一步：${summary.nextAction}`}
                </p>
              )}
              <p
                data-testid="workspace-summary-position"
                className="line-clamp-2 leading-snug text-[var(--muted)]"
              >
                {`上次位置：${summary.positionLabel}`}
              </p>
              <Link
                to={summary.continuePath}
                onClick={onNavigate}
                className="mt-1 flex min-h-9 w-full items-center justify-center rounded-control bg-[var(--panel-bg)] px-2 py-1 text-xs font-medium text-[var(--ink)] transition-colors hover:bg-[var(--state-hover)] focus-visible:outline-2 focus-visible:outline-[var(--ring)]"
              >
                {summary.continueLabel}
              </Link>
            </article>
          </li>
        ))}
      </ul>
    </section>
  )
}
