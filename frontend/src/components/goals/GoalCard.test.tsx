import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import { GOAL_KIND_LABELS, LIFECYCLE_LABELS, type GoalSummary } from '@/lib/clients/goals'
import { describeLocalDeadline, readClock } from '@/lib/local-date'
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


/**
 * 保留的文案（唯一来源）：完成确认三态的状态句属于「空态/状态关键句」，
 * 与 `CompletionConfirmationNotice` 的 §10.3 合同一一对应。
 * 其余断言改为读 `data-*`、`lib/local-date` 的派生值或 `lib/clients/goals` 的标签表。
 */
const COPY = {
  confirmed: '完成条件已确认',
  reconfirm: '完成条件已变更，需重新确认',
  unknown: '尚未完成确认',
  noBackfill: /历史或未完成目标不回填、不推断/,
  noReconfirmOffer: /尚未开放/,
  completedBadge: LIFECYCLE_LABELS.completed,
  /** 没有截止日期时的缺省句（空态句，组件自己拥有）。 */
  noDeadline: '未设（开放学习无需截止日期）',
  examKind: GOAL_KIND_LABELS.exam,
}

/** 卡片的既有展示字段（数据，不是断言用的文案）。 */
const CARD_FIELDS = { name: '通过数据结构考试', shortName: '数据结构' }

/** 固定“今天”（台北 2026-11-07），截止文案才不会随真实日期漂移。 */
const TODAY = '2026-11-07'

function renderCard(overrides: Partial<GoalSummary> = {}, props: Partial<Parameters<typeof GoalCard>[0]> = {}) {
  return render(
    <ul>
      <GoalCard goal={goal(overrides)} todayLocalDate={TODAY} {...props} />
    </ul>,
  )
}

/** 卡片本体。用 role 定位，不依赖任何一行文案。 */
function card(): HTMLElement {
  return screen.getByRole('listitem')
}

/**
 * 截止格：`data-deadline-status` 是它的结构身份，文案只是这一格的渲染结果。
 */
function deadlineCell(): HTMLElement {
  const element = document.querySelector('[data-deadline-status]')
  if (!(element instanceof HTMLElement)) throw new Error('deadline not rendered')
  return element
}

/** 确认日期：只认 `data-confirmation-date` 这个结构标记。 */
function confirmationDate(): HTMLElement {
  const element = document.querySelector('[data-confirmation-date]')
  if (!(element instanceof HTMLElement)) throw new Error('confirmation date not rendered')
  return element
}

describe('GoalCard deadline display', () => {
  it('says the deadline through the shared local-date entry', () => {
    renderCard({ deadline: '2026-11-30' })

    const deadline = deadlineCell()
    expect(deadline).toHaveAttribute('data-deadline-status', 'remaining')
    const expected = describeLocalDeadline('2026-11-30', TODAY)
    expect(deadline).toHaveTextContent('2026-11-30')
    expect(deadline).toHaveTextContent(expected.label)
  })

  it('marks today and overdue by calendar day, not by 24-hour buckets', () => {
    const { unmount } = renderCard({ deadline: TODAY })
    const today = deadlineCell()
    expect(today).toHaveAttribute('data-deadline-status', 'today')
    expect(today).toHaveTextContent(TODAY)
    expect(today).toHaveTextContent(describeLocalDeadline(TODAY, TODAY).label)
    unmount()

    renderCard({ deadline: '2026-10-30' })
    const overdue = deadlineCell()
    expect(overdue).toHaveAttribute('data-deadline-status', 'overdue')
    expect(overdue).toHaveTextContent('2026-10-30')
    expect(overdue).toHaveTextContent(describeLocalDeadline('2026-10-30', TODAY).label)
  })

  it('never reports a missing deadline as zero remaining days', () => {
    renderCard({ deadline: null })

    const deadline = deadlineCell()
    expect(deadline).toHaveAttribute('data-deadline-status', 'not_set')
    expect(deadline).toHaveTextContent(COPY.noDeadline)
    // 没有日期就不该出现任何天数（“还剩 0 天”会引入数字）。
    expect(deadline).not.toHaveTextContent(/\d/)
  })

  it('falls back to the device clock when no today is injected', () => {
    render(<ul><GoalCard goal={goal()} /></ul>)

    // 没有注入“今天”时仍然走同一个入口，且不会说成 0 天。
    const deadline = deadlineCell()
    expect(deadline).toHaveAttribute('data-deadline-status', 'not_set')
    expect(deadline).toHaveTextContent(COPY.noDeadline)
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
      name: CARD_FIELDS.name,
      goalKind: 'exam',
      shortName: CARD_FIELDS.shortName,
      deadline: '2026-11-30',
      lifecycleStatus: 'completed',
      completionConfirmation: {
        intentVersionId: 'intent-1',
        confirmedAt: CONFIRMED_AT,
        status: 'confirmed',
      },
    })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'confirmed')
    expect(notice()).toHaveTextContent(COPY.confirmed)
    const expectedDate = readClock(new Date(CONFIRMED_AT)).todayLocalDate
    expect(confirmationDate()).toHaveAttribute('data-confirmation-date', expectedDate)
    expect(confirmationDate()).toHaveTextContent(expectedDate)

    // 既有展示不受影响：名称、简称、类型、截止、生命周期徽章。
    expect(screen.getByRole('button', { name: CARD_FIELDS.name })).toBeInTheDocument()
    expect(card()).toHaveTextContent(CARD_FIELDS.shortName)
    expect(card()).toHaveTextContent(COPY.examKind)
    expect(deadlineCell()).toHaveAttribute('data-deadline-status', 'remaining')
    expect(deadlineCell()).toHaveTextContent(describeLocalDeadline('2026-11-30', TODAY).label)
    expect(card()).toHaveTextContent(COPY.completedBadge)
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
    expect(notice()).toHaveTextContent(COPY.reconfirm)
    expect(screen.queryByText(COPY.noReconfirmOffer)).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: '重新确认' }))
    // 卡片不自己发请求：只把 goalId 交回页面。
    expect(onReconfirm).toHaveBeenCalledWith('goal-1')
    expect(screen.getByRole('button', { name: goal().name as string })).toBeInTheDocument()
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
    expect(notice().querySelectorAll('button')).toHaveLength(0)
  })

  it('B4c shows the unknown state with no date and no confirmation wording', () => {
    renderCard({
      lifecycleStatus: 'completed',
      completionConfirmation: { intentVersionId: null, confirmedAt: null, status: 'unknown' },
    })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(notice()).toHaveTextContent(COPY.unknown)
    expect(notice()).toHaveTextContent(COPY.noBackfill)
    // unknown 不得读成已确认：结构上就是没有确认日期、也没有 confirmed 状态。
    expect(document.querySelector('[data-confirmation-date]')).toBeNull()
    expect(notice()).not.toHaveAttribute('data-completion-confirmation', 'confirmed')
    expect(card()).toHaveTextContent(COPY.completedBadge)
  })

  it('B5 never shows two confirmation states at once', () => {
    const states = ['unknown', 'confirmed', 'reconfirm_required'] as const
    const headings = {
      unknown: COPY.unknown,
      confirmed: COPY.confirmed,
      reconfirm_required: COPY.reconfirm,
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
      expect(notice()).toHaveAttribute('data-completion-confirmation', status)
      for (const [otherStatus, heading] of Object.entries(headings)) {
        if (otherStatus === status) continue
        expect(notice()).not.toHaveTextContent(heading)
      }
      unmount()
    }
  })

  it('B7 an unfinished goal without any confirmation row reads as unknown', () => {
    renderCard({ lifecycleStatus: 'active' })

    expect(notice()).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(notice()).toHaveTextContent(COPY.unknown)
    expect(screen.queryByText(COPY.confirmed)).not.toBeInTheDocument()
  })
})

describe('GoalCard selection', () => {
  it('reports the selection and its goal id', async () => {
    const user = userEvent.setup()
    const onSelect = vi.fn()
    renderCard({}, { selected: true, onSelect })

    expect(screen.getByRole('button', { name: goal().name as string })).toHaveAttribute(
      'aria-current',
      'true',
    )
    expect(screen.getByRole('listitem')).toHaveAttribute('data-goal-id', 'goal-1')

    await user.click(screen.getByRole('button', { name: '写一个小工具' }))
    expect(onSelect).toHaveBeenCalledWith('goal-1')
  })
})
