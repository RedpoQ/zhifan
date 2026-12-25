/**
 * 内容不可用时的恢复占位。
 *
 * 计划 §6.4：资源被删除/缺失要给出占位与原因，**不把整个工作区判为空**。
 * 这里只负责说明与保留布局；不提供“重新创建”按钮，因为重建属于各领域 owner
 * （笔记 W4、复习 W6、教学 W2）。
 */

export type MissingResourceReason =
  | 'unresolved-ref'
  | 'renderer-unregistered'
  | 'missing-resource'
  | 'load-failed'

export interface MissingResourceViewProps {
  reason: MissingResourceReason
  /** 具体原因（错误信息、原始 kind 等）；只用于说明，不参与判定。 */
  detail?: string
}

const TITLES: Record<MissingResourceReason, string> = {
  'unresolved-ref': '这块内容无法恢复',
  'renderer-unregistered': '暂不支持显示这类内容',
  'missing-resource': '内容已被删除或不可访问',
  'load-failed': '内容加载失败',
}

const MESSAGES: Record<MissingResourceReason, string> = {
  'unresolved-ref': '保存的引用使用了当前版本不认识的内容类型；布局与其他标签仍然保留。',
  'renderer-unregistered': '该内容类型的视图尚未接入；标签与布局保留，接入后会自动显示。',
  'missing-resource': '它可能已被删除或不再属于当前工作区；其它内容不受影响。',
  'load-failed': '可以稍后重试；失败只影响这个分区，不会清空其它内容。',
}

export function MissingResourceView({ reason, detail }: MissingResourceViewProps) {
  return (
    <div
      role="status"
      data-testid="workspace-missing-resource"
      data-reason={reason}
      className="m-3 rounded-2xl border border-dashed border-[var(--border)] bg-[var(--panel-bg)] px-5 py-6 text-left"
    >
      <p className="text-sm font-semibold text-[var(--ink)]">{TITLES[reason]}</p>
      <p className="mt-2 text-sm leading-6 text-[var(--secondary)]">{MESSAGES[reason]}</p>
      {detail ? (
        <p className="mt-3 break-words rounded-xl bg-[var(--surface-soft)] px-3 py-2 font-mono text-xs text-[var(--secondary)]">
          {detail}
        </p>
      ) : null}
    </div>
  )
}
