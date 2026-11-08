import type { CompletionConfirmation } from '@/lib/clients/goals'
import { readClock } from '@/lib/local-date'

/**
 * 完成确认的三态展示（`docs/architecture/DESKTOP_V1_CONTRACTS.md` §10.3）。
 *
 * 纯展示：不请求、不写、不持状态，也没有任何可点元素。`reconfirm_required`
 * 对应的动作还没有 HTTP 端点（`PENDING_APPROVAL`），所以这里只陈述事实，
 * 不提供“重新确认”按钮。
 *
 * 三态文案各自独立，不合并、不省略：
 * - `unknown`：尚未完成确认 + 不回填、不推断（历史或未完成目标没有确认行，
 *   这不是待办，也不能被显示成“已确认”）；
 * - `confirmed`：完成条件已确认 + 确认日期（日期只经 `lib/local-date` 的计算
 *   入口把瞬时换算成设备时区的日历日，不截 ISO 字符串）；
 * - `reconfirm_required`：完成条件已变更，需重新确认 + 该动作尚未开放。
 */
export type CompletionConfirmationNoticeProps = {
  confirmation: CompletionConfirmation
  /**
   * 把 `confirmedAt` 瞬时换算成哪个时区的日历日。省略时取设备时区（与页面
   * 其他日期一致）；测试注入固定时区，避免随运行环境漂移。
   */
  timeZone?: string
}

const HEADINGS: Record<CompletionConfirmation['status'], string> = {
  confirmed: '完成条件已确认',
  reconfirm_required: '完成条件已变更，需重新确认',
  unknown: '尚未完成确认',
}

const NOTES: Record<CompletionConfirmation['status'], string | null> = {
  confirmed: null,
  reconfirm_required: '重新确认操作尚未开放，此状态只需知晓。',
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
}: CompletionConfirmationNoticeProps) {
  const { status } = confirmation
  const note = NOTES[status]
  // `unknown` 不显示任何日期；`reconfirm_required` 只陈述状态。
  const confirmedOn =
    status === 'confirmed' ? localDateOfConfirmation(confirmation.confirmedAt, timeZone) : null

  return (
    <p
      className="mt-2 text-sm text-[var(--ink)]"
      data-completion-confirmation={status}
    >
      <span className="font-medium">{HEADINGS[status]}</span>
      {confirmedOn ? (
        <span className="text-[var(--muted-ink)]" data-confirmation-date={confirmedOn}>
          {' '}
          · 确认日期 {confirmedOn}
        </span>
      ) : null}
      {note ? <span className="block text-[var(--muted-ink)]">{note}</span> : null}
    </p>
  )
}
