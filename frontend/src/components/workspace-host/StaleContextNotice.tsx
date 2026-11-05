/**
 * `STALE_CONTEXT` 只读降级：结果属于已关闭/已更换的分区时，这里只说明原目标，
 * 并允许用户**显式**在新标签打开结果；不写任何分区。
 */

import type { ContextStaleReason } from '@/lib/workspace/context-envelope'

const REASON_COPY: Record<ContextStaleReason, string> = {
  'pane-closed': '原分区已关闭',
  'tab-closed': '原标签已关闭',
  'resource-changed': '原标签已换成别的内容',
  'revision-changed': '原内容已有新版本',
}

export interface StaleContextNoticeProps {
  reason: ContextStaleReason
  /** 结果所属资源的人类可读名，例如「笔记 · note_1」。 */
  openableLabel: string
  /** 冻结目标的位置，例如「pane_1 / tab_1」。 */
  targetLabel: string
  opened: boolean
  onOpen: () => void
}

export function StaleContextNotice({
  reason,
  openableLabel,
  targetLabel,
  opened,
  onOpen,
}: StaleContextNoticeProps) {
  return (
    <div
      role="status"
      data-testid="stale-context-notice"
      data-code="STALE_CONTEXT"
      className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-soft)] p-2"
    >
      <p className="text-xs font-medium text-[var(--ink)]">
        只读：{REASON_COPY[reason]}
      </p>
      <p className="text-xs text-[var(--secondary)]" data-testid="context-openable">
        结果属于 {openableLabel}（原分区 {targetLabel}），不会写入其它分区。
      </p>
      <button
        type="button"
        data-testid="context-open-result"
        disabled={opened}
        onClick={onOpen}
        className="rounded-lg border border-[var(--border)] px-2 py-1 text-xs font-medium text-[var(--ink)] disabled:opacity-50"
      >
        {opened ? '已在新标签打开' : '在新标签打开结果'}
      </button>
    </div>
  )
}
