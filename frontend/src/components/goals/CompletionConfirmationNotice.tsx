import { Button } from '@/components/ui/button'
import type { CompletionConfirmation } from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'

/**
 * 完成确认的三态展示（`docs/architecture/DESKTOP_V1_CONTRACTS.md` §10.3）。
 *
 * 展示组件：不请求、不写、不持状态。唯一可能的动作「重新确认」也不在这里执行，
 * 只把点击交回页面（`onReconfirm`），进行中与失败由页面通过 `pending` / `error`
 * 传回来；省略 `onReconfirm` 时就是纯展示模式，不渲染任何按钮。
 *
 * 三态文案各自独立，不合并、不省略：
 * - `unknown`：尚未完成确认 + 不回填、不推断（历史或未完成目标没有确认行，
 *   这不是待办，也不能被显示成“已确认”）；
 * - `confirmed`：完成条件已确认 + 确认日期（日期只经 `lib/local-date` 的计算
 *   入口把瞬时换算成设备时区的日历日，不截 ISO 字符串）；
 * - `reconfirm_required`：完成条件已变更，**可以**重新确认——按钮只在这一态、
 *   且只有页面提供动作时才出现；`unknown` / `confirmed` 没有按钮，也没有
 *   禁用态占位。
 */
export type CompletionConfirmationNoticeProps = {
  confirmation: CompletionConfirmation
  /**
   * 把 `confirmedAt` 瞬时换算成哪个时区的日历日。省略时取设备时区（与页面
   * 其他日期一致）；测试注入固定时区，避免随运行环境漂移。
   */
  timeZone?: string
  /**
   * 重新确认的动作。由页面拥有请求与状态；省略时只展示状态，不提供动作。
   */
  onReconfirm?: () => void
  /** 重新确认进行中：按钮禁用、文案表明进行中，防止重复点击。 */
  pending?: boolean
  /** 最近一次重新确认的失败原因；成功时不显示。 */
  error?: string | null
}

const HEADINGS: Record<CompletionConfirmation['status'], string> = {
  confirmed: '完成条件已确认',
  reconfirm_required: '完成条件已变更，需重新确认',
  unknown: '尚未完成确认',
}

const NOTES: Record<CompletionConfirmation['status'], string | null> = {
  confirmed: null,
  reconfirm_required: '完成条件已变更，可以重新确认。',
  unknown: '历史或未完成目标不回填、不推断。',
}

/**
 * 确认时刻 → 本地日历日。缺值或无法解析时返回 `null`（宁可不显示日期，也不
 * 显示一个猜出来的日期）。
 */
function localDateOfConfirmation(
  confirmedAt: string | null,
  timeZone?: string,
): string | null {
  if (!confirmedAt) return null
  const instant = new Date(confirmedAt)
  if (Number.isNaN(instant.getTime())) return null
  // 唯一入口：由 `readClock` 把瞬时换算成指定/设备时区的日历日。
  return readClock(instant, timeZone).todayLocalDate
}

export function CompletionConfirmationNotice({
  confirmation,
  timeZone,
  onReconfirm,
  pending = false,
  error = null,
}: CompletionConfirmationNoticeProps) {
  const { status } = confirmation
  const note = NOTES[status]
  // `unknown` 不显示任何日期；`reconfirm_required` 只陈述状态。
  const confirmedOn =
    status === 'confirmed' ? localDateOfConfirmation(confirmation.confirmedAt, timeZone) : null
  // 动作只在 `reconfirm_required` 出现；没有动作时也不留禁用态占位。
  const showReconfirm = status === 'reconfirm_required' && onReconfirm !== undefined

  return (
    <div
      className="mt-2 text-sm text-[var(--ink)]"
      data-completion-confirmation={status}
    >
      <p>
        <span className="font-medium">{HEADINGS[status]}</span>
        {confirmedOn ? (
          <span className="text-[var(--muted-ink)]" data-confirmation-date={confirmedOn}>
            {' '}
            · 确认日期 {confirmedOn}
          </span>
        ) : null}
        {note ? <span className="block text-[var(--muted-ink)]">{note}</span> : null}
      </p>
      {showReconfirm ? (
        <div className="mt-2 flex flex-wrap items-center gap-2">
          <Button type="button" variant="secondary" disabled={pending} onClick={onReconfirm}>
            {pending ? '正在重新确认…' : '重新确认'}
          </Button>
          {pending ? (
            <span className="text-[var(--muted-ink)]" role="status">
              正在重新确认，请稍候。
            </span>
          ) : null}
        </div>
      ) : null}
      {status === 'reconfirm_required' && error ? (
        <p role="alert" className="mt-1 text-[var(--destructive)]" data-reconfirm-error="">
          {error}
        </p>
      ) : null}
    </div>
  )
}
