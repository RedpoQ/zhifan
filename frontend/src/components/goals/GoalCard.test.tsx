import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { GoalSummary } from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'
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
    completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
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

describe('GoalCard completion confirmation (B4/B5/B7)', () => {
  const CONFIRMED_AT = '2026-11-07T00:00:00+00:00'

  function notice(): HTMLElement {
    const element = document.querySelector('[data-completion-confirmation]')
    if (!(element instanceof HTMLElement)) throw new Error('notice not rendered')
    return element
  }

  it('B4a shows the confirmed state and keeps the existing card content', () => {
    renderCard({
      name: '通过数据结构考试',
      goalKind: 'exam',
      shortName: '数据结构',
      deadline: '2026-11-30',
      lifecycleStatus: 'completed',
      completionConfirmation: {
        intentVersionId: 'intent-1',
        confirmedAt: CONFIRMED_AT,
        status: 'confirmed',
      },
    })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'confirmed')
    expect(screen.getByText('完成条件已确认')).toBeInTheDocument()
    const expectedDate = readClock(new Date(CONFIRMED_AT)).todayLocalDate
    expect(screen.getByText(`· 确认日期 ${expectedDate}`)).toHaveAttribute(
      'data-confirmation-date',
      expectedDate,
    )

    // 既有展示不受影响：名称、简称、类型、截止、生命周期徽章。
    expect(screen.getByRole('button', { name: '通过数据结构考试' })).toBeInTheDocument()
    expect(screen.getByText('数据结构')).toBeInTheDocument()
    expect(screen.getByText('考试')).toBeInTheDocument()
    expect(screen.getByText('2026-11-30（还剩 23 天）')).toHaveAttribute(
      'data-deadline-status',
      'remaining',
    )
    expect(screen.getByText('目标已完成')).toBeInTheDocument()
  })

  it('B4b shows the reconfirm-required state and offers the action when the page wires it', async () => {
    const user = userEvent.setup()
    const onReconfirm = vi.fn()
    renderCard(
      {
        lifecycleStatus: 'completed',
        completionConfirmation: {
          intentVersionId: 'intent-1',
          confirmedAt: CONFIRMED_AT,
          status: 'reconfirm_required',
        },
      },
      { onReconfirm },
    )

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(screen.getByText('完成条件已变更，需重新确认')).toBeInTheDocument()
    expect(screen.getByText(/可以重新确认/)).toBeInTheDocument()
    expect(screen.queryByText(/尚未开放/)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重新确认' }))
    // 卡片不自己发请求：只把 goalId 交回页面。
    expect(onReconfirm).toHaveBeenCalledWith('goal-1')
    expect(screen.getByText('写一个小工具')).toBeInTheDocument()
  })

  it('B4b2 shows the reconfirm-required state without any action when the page provides none', () => {
    renderCard({
      lifecycleStatus: 'completed',
      completionConfirmation: {
        intentVersionId: 'intent-1',
        confirmedAt: CONFIRMED_AT,
        status: 'reconfirm_required',
      },
    })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    // 没有动作就不画按钮，也不留禁用占位。
    expect(screen.queryByRole('button', { name: /重新确认/ })).not.toBeInTheDocument()
    expect(notice().querySelectorAll('button')).toHaveLength(0)
  })

  it('B4c shows the unknown state with no date and no confirmation wording', () => {
    renderCard({
      lifecycleStatus: 'completed',
      completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
    })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(screen.getByText('尚未完成确认')).toBeInTheDocument()
    expect(screen.getByText(/历史或未完成目标不回填、不推断/)).toBeInTheDocument()
    expect(screen.queryByText(/已确认/)).not.toBeInTheDocument()
    expect(document.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.getByText('目标已完成')).toBeInTheDocument()
  })

  it('B5 never shows two confirmation states at once', () => {
    const states = ['unknown', 'confirmed', 'reconfirm_required'] as const
    const headings = {
      unknown: '尚未完成确认',
      confirmed: '完成条件已确认',
      reconfirm_required: '完成条件已变更，需重新确认',
    } as const

    for (const status of states) {
      const { unmount } = renderCard({
        completionConfirmation: {
          intentVersionId: status === 'unknown' ? null : 'intent-1',
          confirmedAt: status === 'unknown' ? null : CONFIRMED_AT,
          status,
        },
      })

      expect(document.querySelectorAll('[data-completion-confirmation]')).toHaveLength(1)
      for (const [otherStatus, heading] of Object.entries(headings)) {
        if (otherStatus === status) continue
        expect(screen.queryByText(heading)).not.toBeInTheDocument()
      }
      unmount()
    }
  })

  it('B7 an unfinished goal without any confirmation row reads as unknown', () => {
    renderCard({ lifecycleStatus: 'active' })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(screen.getByText('尚未完成确认')).toBeInTheDocument()
    expect(screen.queryByText('完成条件已确认')).not.toBeInTheDocument()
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
