import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { CompletionConfirmation } from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'
import { CompletionConfirmationNotice } from './CompletionConfirmationNotice'

const CONFIRMED_AT = '2026-11-07T00:00:00+00:00'

function confirmation(overrides: Partial<CompletionConfirmation> = {}): CompletionConfirmation {
  return { intentVersionId: null, confirmedAt: null, status: 'unknown', ...overrides }
}

function renderNotice(
  overrides: Partial<CompletionConfirmation> = {},
  timeZone = 'Asia/Taipei',
  props: Partial<Parameters<typeof CompletionConfirmationNotice>[0]> = {},
): HTMLElement {
  const { container } = render(
    <CompletionConfirmationNotice
      confirmation={confirmation(overrides)}
      timeZone={timeZone}
      {...props}
    />,
  )
  const notice = container.querySelector('[data-completion-confirmation]')
  if (!(notice instanceof HTMLElement)) throw new Error('notice not rendered')
  return notice
}

describe('CompletionConfirmationNotice B1: confirmed', () => {
  it('says the completion conditions were confirmed and shows the local calendar day', () => {
    const notice = renderNotice({
      status: 'confirmed',
      intentVersionId: 'intent-1',
      confirmedAt: CONFIRMED_AT,
    })

    expect(notice).toHaveAttribute('data-completion-confirmation', 'confirmed')
    expect(screen.getByText('完成条件已确认')).toBeInTheDocument()

    // 日期只经 lib/local-date 的唯一入口算出；台北时区下是同一个日历日。
    const expected = readClock(new Date(CONFIRMED_AT), 'Asia/Taipei').todayLocalDate
    expect(expected).toBe('2026-11-07')
    expect(screen.getByText(/确认日期 2026-11-07/)).toHaveAttribute(
      'data-confirmation-date',
      expected,
    )
  })

  it('never truncates the ISO string into a fake local date', () => {
    render(
      <CompletionConfirmationNotice
        confirmation={confirmation({
          status: 'confirmed',
          intentVersionId: 'intent-1',
          confirmedAt: CONFIRMED_AT,
        })}
        timeZone="America/Los_Angeles"
      />,
    )

    // 同一瞬时在西八区仍是 11-06；直接截 ISO 字符串会错成 11-07。
    expect(screen.getByText(/确认日期 2026-11-06/)).toBeInTheDocument()
    expect(screen.queryByText(/确认日期 2026-11-07/)).not.toBeInTheDocument()
  })

  it('renders no button and no mastery claim, even when a handler is wired', () => {
    const notice = renderNotice(
      {
        status: 'confirmed',
        intentVersionId: 'intent-1',
        confirmedAt: CONFIRMED_AT,
      },
      'Asia/Taipei',
      { onReconfirm: () => {} },
    )

    // confirmed 不是动作态：即使页面给了动作回调，也不得长出按钮或禁用占位。
    expect(notice.querySelectorAll('button')).toHaveLength(0)
    expect(screen.queryByRole('button')).not.toBeInTheDocument()
    expect(screen.queryByText(/%|已掌握|掌握率/)).not.toBeInTheDocument()
  })
})

describe('CompletionConfirmationNotice B2: reconfirm_required', () => {
  const reconfirm: Partial<CompletionConfirmation> = {
    status: 'reconfirm_required',
    intentVersionId: 'intent-1',
    confirmedAt: CONFIRMED_AT,
  }

  it('says the conditions changed and that they can be reconfirmed', () => {
    const notice = renderNotice(reconfirm)

    expect(notice).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(screen.getByText('完成条件已变更，需重新确认')).toBeInTheDocument()
    expect(screen.getByText(/可以重新确认/)).toBeInTheDocument()
    // 端点上线后，“尚未开放”不再成立。
    expect(screen.queryByText(/尚未开放/)).not.toBeInTheDocument()
    // 纯展示模式（没有动作回调）：没有按钮，也没有禁用态占位。
    expect(notice.querySelectorAll('button')).toHaveLength(0)
    // 不泄漏成“已确认”。
    expect(screen.queryByText('完成条件已确认')).not.toBeInTheDocument()
  })

  it('offers exactly one reconfirm button and disables it while pending', async () => {
    const user = userEvent.setup()
    const onReconfirm = vi.fn()
    const notice = renderNotice(reconfirm, 'Asia/Taipei', { onReconfirm })

    const button = within(notice).getByRole('button', { name: '重新确认' })
    expect(button).toBeEnabled()
    await user.click(button)
    expect(onReconfirm).toHaveBeenCalledTimes(1)

    const pendingNotice = renderNotice(reconfirm, 'Asia/Taipei', { onReconfirm, pending: true })
    const pendingButton = within(pendingNotice).getByRole('button', { name: /正在重新确认/ })
    expect(pendingButton).toBeDisabled()
    expect(within(pendingNotice).getAllByRole('button')).toHaveLength(1)
  })

  it('shows the failure reason without ever looking confirmed', () => {
    const notice = renderNotice(reconfirm, 'Asia/Taipei', {
      onReconfirm: () => {},
      error: '完成条件已被更新，请刷新后重试。',
    })

    expect(within(notice).getByRole('alert')).toHaveTextContent(
      '完成条件已被更新，请刷新后重试。',
    )
    expect(notice).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText('完成条件已确认')).not.toBeInTheDocument()
  })
})

describe('CompletionConfirmationNotice B3: unknown', () => {
  it('says there is no completion confirmation and promises no backfill', () => {
    const notice = renderNotice({ status: 'unknown' })

    expect(notice).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(screen.getByText('尚未完成确认')).toBeInTheDocument()
    expect(screen.getByText(/历史或未完成目标不回填、不推断/)).toBeInTheDocument()
    // 不得出现“已确认”字样，也不得出现任何日期。
    expect(screen.queryByText(/已确认/)).not.toBeInTheDocument()
    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText(/确认日期/)).not.toBeInTheDocument()
  })

  it('shows no date even if a value leaks into confirmedAt', () => {
    const notice = renderNotice({
      status: 'unknown',
      intentVersionId: null,
      confirmedAt: CONFIRMED_AT,
    })

    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText(/2026-11-07/)).not.toBeInTheDocument()
  })

  it('renders no button, even when a handler is wired', () => {
    const notice = renderNotice({ status: 'unknown' }, 'Asia/Taipei', { onReconfirm: () => {} })
    // unknown 是承诺（不回填、不推断），不是待办：不得有按钮或禁用占位。
    expect(notice.querySelectorAll('button')).toHaveLength(0)
  })
})
