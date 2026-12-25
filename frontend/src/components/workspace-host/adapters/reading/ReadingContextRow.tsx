/**
 * 阅读标签的**一行**上下文（方案 A）：左侧真实来源字段，右侧唯一可选的下一步。
 *
 * 为什么不是 `SourceBar`：`SourceBar` 是跨视图的整条（带底色、边框、内联状态位与
 * 长句），笔记与复习两个视图也在用它，形状被它自己的测试锁住。阅读标签需要的是
 * 同一批**事实**换一种排版：
 *
 * ```text
 * 资料名 › 单元 · 修订 r3  ⓘ                          下一个单元
 * ```
 *
 * 三条不许回退的边界：
 * - **分隔符是静态文本**（`aria-hidden` 的 `›`），不是可点的面包屑：不做「资料 → 单元」
 *   的导航层级（`DECISION_UX_DIRECTION.md` §4.2 / `UX_PATTERN_MATRIX.md` P-17）；
 *   这一行里唯一的真实链接仍然是场景之外的那一个，没有第二个导航出口。
 * - **长句折进 `ⓘ`，默认折叠**：状态位（如「有 1 条限制说明」）与「为什么不可点击」
 *   都收进浮层，收起时不占高度（绝对定位，不把 32px 的行撑成两行）。
 * - **没有派生动作就整块不渲染**：右侧不留空容器、不写「无更多单元」这类占位。
 *
 * 下一步为什么是 `<button>` 而不是 `<a>`：它是**打开工作区里的另一个内容**（
 * `openContent`：开/切标签，不改路由），不是页面跳转；写成链接会造出第二个
 * 「对象可以用 URL 打开」的真相。视觉上按文字链接弱化（无边框、无底色、悬停下划线）。
 *
 * 判定与措辞不在这里复制：能不能回到阅读位置、以及真实原因的唯一所有者是
 * `SourceBar.tsx` 的 `sourceBarLinkState`。
 */

import { useId, useState } from 'react'
import { Info } from 'lucide-react'
import { Link, useInRouterContext } from 'react-router-dom'

import type { SourceSegment } from '@/components/workspace-host/SourceBar'
import type { ContentNextStep, NextStep } from '@/lib/workspace/next-step'
import { sourceBarLinkState } from '@/lib/workspace/source-link-state'

const STEP_CLASS =
  'rounded px-1 text-[var(--primary)] underline decoration-[var(--border)] underline-offset-2 hover:decoration-[var(--primary)]'

export type ReadingContextRowProps = {
  /** 真实来源字段（资料名 / 单元 · 修订）；空字段整段省略。 */
  segments: SourceSegment[]
  /** 真实状态位（「无法定位原文」「按页定位」「有 N 条限制说明」）。 */
  status?: string | null
  /** 缺回看路由时的真实原因（这里恒为「已经在这次的阅读位置」这类真事实）。 */
  notLinkableReason?: string | null
  /** 从已加载事实派生的步骤；空数组时右侧整块不渲染。 */
  steps: readonly NextStep[]
  /** 内容步骤的打开方式（开/切工作区标签，不改路由）。 */
  onOpen: (step: ContentNextStep) => void
  /** 无障碍名称，默认「阅读来源」。 */
  label?: string
}

export function ReadingContextRow({
  segments,
  status,
  notLinkableReason,
  steps,
  onOpen,
  label = '阅读来源',
}: ReadingContextRowProps) {
  const inRouter = useInRouterContext()
  const detailsId = useId()
  const [open, setOpen] = useState(false)

  const visible = segments.filter((segment) => (segment.text ?? '').trim().length > 0)
  const statusText = (status ?? '').trim()
  if (visible.length === 0 && statusText.length === 0) return null
  const { reason } = sourceBarLinkState({ inRouter, to: null, notLinkableReason })

  return (
    <div
      data-testid="reading-context-row"
      className="relative flex h-8 shrink-0 items-center gap-2 px-3 text-xs text-[var(--secondary)]"
    >
      <div
        data-testid="source-bar"
        role="note"
        aria-label={`${label}（不可点击）`}
        title={reason}
        className="flex min-w-0 items-center gap-1 overflow-hidden"
      >
        {visible.map((segment, index) => (
          <span key={segment.key} className="inline-flex min-w-0 items-center gap-1">
            {index > 0 ? <span aria-hidden="true">›</span> : null}
            <span
              data-testid={segment.testId}
              className={
                index === 0
                  ? 'truncate font-medium text-[var(--ink)]'
                  : 'truncate text-[var(--secondary)]'
              }
            >
              {segment.text}
            </span>
          </span>
        ))}
      </div>

      <button
        type="button"
        aria-label="来源说明"
        aria-expanded={open}
        aria-controls={detailsId}
        title="来源限制与不可点击的原因"
        onClick={() => setOpen((value) => !value)}
        className="shrink-0 rounded-full p-1 leading-none text-[var(--secondary)] hover:bg-[var(--state-hover)] hover:text-[var(--ink)]"
      >
        <Info aria-hidden="true" className="h-3.5 w-3.5" />
      </button>

      <div
        id={detailsId}
        data-testid="reading-context-details"
        hidden={!open}
        className="absolute left-3 top-full z-10 max-w-md space-y-1 rounded-card border border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-xs text-[var(--secondary)] shadow-card"
      >
        {statusText.length > 0 ? (
          <p data-testid="source-bar-status" className="text-[var(--ink)]">
            {statusText}
          </p>
        ) : null}
        <p data-testid="source-bar-static">{reason}</p>
      </div>

      {steps.length > 0 ? (
        <div data-testid="reading-context-next" className="ml-auto flex shrink-0 items-center gap-2">
          {steps.map((step) =>
            step.content ? (
              <button key={step.id} type="button" onClick={() => onOpen(step)} className={STEP_CLASS}>
                {step.label}
              </button>
            ) : (
              <NextStepAnchor key={step.id} to={step.to} label={step.label} inRouter={inRouter} />
            ),
          )}
        </div>
      ) : null}
    </div>
  )
}

/**
 * 页面步骤（例如「还没有复习任务」→ `/review`）：有路由就客户端跳转，没有就退回
 * 普通锚点——与 `NextStepBar` 同一个约束（工作区视图可能在 `RouterProvider` 之外挂载，
 * `<Link>` 在那里会抛错）。
 */
function NextStepAnchor({ to, label, inRouter }: { to: string; label: string; inRouter: boolean }) {
  // `useInRouterContext()` 在无 Router 时返回 `false` 而不是抛错，所以这里的条件
  // 渲染不会破坏 hook 顺序（同 `NextStepBar`）。
  if (inRouter) {
    return (
      <Link to={to} className={STEP_CLASS}>
        {label}
      </Link>
    )
  }
  return (
    <a href={to} className={STEP_CLASS}>
      {label}
    </a>
  )
}
