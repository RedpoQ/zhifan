import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'

import type { CompletionConfirmation } from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'
import { CompletionConfirmationNotice } from './CompletionConfirmationNotice'


/**
 * 保留的文案（唯一来源，见报告）：完成确认三态的状态句（§10.3 合同）+ 错误原文。
 * 日期、状态、动作都断言结构（`data-confirmation-date` / `data-completion-confirmation` / role）。
 */
const COPY = {
  confirmed: '完成条件已确认',
  reconfirm: '完成条件已变更，需重新确认',
  unknown: '尚未完成确认',
  noBackfill: /历史或未完成目标不回填、不推断/,
  reconfirmAllowed: /可以重新确认/,
  reconfirmError: '完成条件已被更新，请刷新后重试。',
  /** 已下线的话术（反向断言用）。 */
  retiredNotYet: /尚未开放/,
  masteryWording: /%|已掌握|掌握率/,
  confirmedWording: /已确认/,
  dateWording: /确认日期/,
}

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

/** 确认日期：只认 `data-confirmation-date` 这个结构标记，不靠日期文案定位。 */
function confirmationDate(): HTMLElement {
  const element = document.querySelector('[data-confirmation-date]')
  if (!(element instanceof HTMLElement)) throw new Error('confirmation date not rendered')
  return element
}

describe('CompletionConfirmationNotice B1: confirmed', () => {
  it('says the completion conditions were confirmed and shows the local calendar day', () => {
    const notice = renderNotice({
      status: 'confirmed',
      intentVersionId: 'intent-1',
      confirmedAt: CONFIRMED_AT,
    })

    expect(notice).toHaveAttribute('data-completion-confirmation', 'confirmed')
    expect(notice).toHaveTextContent(COPY.confirmed)

    // 日期只经 lib/local-date 的唯一入口算出；台北时区下是同一个日历日。
    const expected = readClock(new Date(CONFIRMED_AT), 'Asia/Taipei').todayLocalDate
    expect(expected).toBe('2026-11-07')
    expect(confirmationDate()).toHaveAttribute('data-confirmation-date', expected)
    expect(confirmationDate()).toHaveTextContent(expected)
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
    expect(confirmationDate()).toHaveAttribute('data-confirmation-date', '2026-11-06')
    expect(confirmationDate()).toHaveTextContent('2026-11-06')
    // 不得出现被截断出来的那个错日期。
    expect(confirmationDate()).not.toHaveTextContent('2026-11-07')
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
    expect(screen.queryByText(COPY.masteryWording)).not.toBeInTheDocument()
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
    expect(notice).toHaveTextContent(COPY.reconfirm)
    expect(notice).toHaveTextContent(COPY.reconfirmAllowed)
    // 端点上线后，“尚未开放”不再成立。
    expect(screen.queryByText(COPY.retiredNotYet)).not.toBeInTheDocument()
    // 纯展示模式（没有动作回调）：没有按钮，也没有禁用态占位。
    expect(notice.querySelectorAll('button')).toHaveLength(0)
    // 不泄漏成“已确认”。
    expect(screen.queryByText(COPY.confirmed)).not.toBeInTheDocument()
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
      error: COPY.reconfirmError,
    })

    expect(within(notice).getByRole('alert')).toHaveTextContent(COPY.reconfirmError)
    expect(notice).toHaveAttribute('data-completion-confirmation', 'reconfirm_required')
    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText(COPY.confirmed)).not.toBeInTheDocument()
  })
})

describe('CompletionConfirmationNotice B3: unknown', () => {
  it('says there is no completion confirmation and promises no backfill', () => {
    const notice = renderNotice({ status: 'unknown' })

    expect(notice).toHaveAttribute('data-completion-confirmation', 'unknown')
    expect(notice).toHaveTextContent(COPY.unknown)
    expect(notice).toHaveTextContent(COPY.noBackfill)
    // 不得出现“已确认”字样，也不得出现任何日期。
    expect(screen.queryByText(COPY.confirmedWording)).not.toBeInTheDocument()
    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText(COPY.dateWording)).not.toBeInTheDocument()
  })

  it('shows no date even if a value leaks into confirmedAt', () => {
    const notice = renderNotice({
      status: 'unknown',
      intentVersionId: null,
      confirmedAt: CONFIRMED_AT,
    })

    expect(notice.querySelector('[data-confirmation-date]')).toBeNull()
    expect(screen.queryByText('2026-11-07')).not.toBeInTheDocument()
  })

  it('renders no button, even when a handler is wired', () => {
    const notice = renderNotice({ status: 'unknown' }, 'Asia/Taipei', { onReconfirm: () => {} })
    // unknown 是承诺（不回填、不推断），不是待办：不得有按钮或禁用占位。
    expect(notice.querySelectorAll('button')).toHaveLength(0)
  })
})
