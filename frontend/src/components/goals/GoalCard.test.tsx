import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { GoalSummary } from '@/lib/clients/goals'
import { GoalCard } from './GoalCard'

function goal(overrides: Partial<GoalSummary> = {}): GoalSummary {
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

/** 固定“今天”（台北 2026-11-07），截止文案才不会随真实日期漂移。 */
const TODAY = '2026-11-07'

function renderCard(overrides: Partial<GoalSummary> = {}, props: Partial<Parameters<typeof GoalCard>[0]> = {}) {
  return render(
    <ul>
      <GoalCard goal={goal(overrides)} todayLocalDate={TODAY} {...props} />
    </ul>,
  )
}

describe('GoalCard deadline display', () => {
  it('says the deadline through the shared local-date entry', () => {
    renderCard({ deadline: '2026-11-30' })

    const deadline = screen.getByText('2026-11-30（还剩 23 天）')
    expect(deadline).toHaveAttribute('data-deadline-status', 'remaining')
  })

  it('marks today and overdue by calendar day, not by 24-hour buckets', () => {
    const { unmount } = renderCard({ deadline: TODAY })
    expect(screen.getByText('2026-11-07（今天到期）')).toHaveAttribute(
      'data-deadline-status',
      'today',
    )
    unmount()

    renderCard({ deadline: '2026-10-30' })
    expect(screen.getByText('2026-10-30（已逾期 8 天）')).toHaveAttribute(
      'data-deadline-status',
      'overdue',
    )
  })

  it('never reports a missing deadline as zero remaining days', () => {
    renderCard({ deadline: null })

    const deadline = screen.getByText('未设（开放学习无需截止日期）')
    expect(deadline).toHaveAttribute('data-deadline-status', 'not_set')
    expect(screen.queryByText(/还剩 0 天/)).not.toBeInTheDocument()
  })

  it('falls back to the device clock when no today is injected', () => {
    render(<ul><GoalCard goal={goal()} /></ul>)

    // 没有注入“今天”时仍然走同一个入口，且不会说成 0 天。
    expect(screen.getByText('未设（开放学习无需截止日期）')).toHaveAttribute(
      'data-deadline-status',
      'not_set',
    )
  })
})

describe('GoalCard selection', () => {
  it('reports the selection and its goal id', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn()
    renderCard({}, { selected: true, onSelect })

    expect(screen.getByRole('button', { name: '写一个小工具' })).toHaveAttribute(
      'aria-current',
      'true',
    )
    expect(screen.getByRole('listitem')).toHaveAttribute('data-goal-id', 'goal-1')

    await user.click(screen.getByRole('button', { name: '写一个小工具' }))
    expect(onSelect).toHaveBeenCalledWith('goal-1')
  })
})
