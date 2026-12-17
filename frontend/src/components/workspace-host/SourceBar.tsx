/**
 * 来源条：中央工作区里跨视图统一的**来源事实行**。
 *
 * 定位没变：来源条只陈述「这条内容来自哪里」，不承担第二套导航（`P-17`）。区别只在
 * **能不能回到这次的阅读位置**这一个真实事实：
 *
 * - 拿到 `to`（`/read/:documentId/:unitId`，该路由真实存在：`routes/index.tsx`）时，
 *   给一个「回到原文」链接，旁边仍标明它只用于回看这条来源；
 * - 没有 `to` 时**不说「没有路由」**（那是假事实），而是说这一条来源为什么没有可回看
 *   的位置：由调用方传 `notLinkableReason`（例如「只有文档级定位，没有单元定位」）。
 *
 * 没有路由上下文的宿主（测试直接渲染渲染器、将来的独立宿主）不渲染链接：`<Link>`
 * 需要 Router（`useInRouterContext()` 在这个场合返回 `false` 而不抛错，同
 * `NextStepBar.tsx`）。此时如实说「当前渲染宿主没有路由」，不假装是「没有路由可去」。
 *
 * 冻结接口边界：`ViewAdapter` 与 `ContentRef` 的形状都不动，事实由各渲染器从自己
 * 已经加载到的数据里取，通过 `segments` 传进来。空字段（`null`/`undefined`/空串）
 * 整段省略，不留占位符；全部为空时整条不渲染。
 */

import type { ReactNode } from 'react'
import { Link, useInRouterContext } from 'react-router-dom'

import { sourceBarLinkState } from '@/lib/workspace/source-link-state'

export type SourceSegment = {
  /** 稳定 key，只用于 React 列表。 */
  key: string
  /** 真实字段文本；空串会在渲染时被省略。 */
  text: string | null | undefined
  /** 需要保持既有测试/诊断钩子的片段（例如 `reading-meta`）。 */
  testId?: string
}

export type SourceBarProps = {
  segments: SourceSegment[]
  /** 状态位：只放真实状态（例如「无法定位原文」「按页定位」）。 */
  status?: string | null
  /** 无障碍名称，默认「来源」。 */
  label?: string
  /** 右侧附加内容（目前没有使用方，保留给宿主放关闭/折叠等外壳动作）。 */
  actions?: ReactNode
  /**
   * 这次的阅读位置（`/read/:documentId/:unitId`）。有它才渲染「回到原文」；
   * 它只是回看入口，不是第二个导航栏。
   */
  to?: string | null
  /**
   * 缺 `to` 时的真实原因（例如「只有文档级定位，没有单元定位」）。
   * 缺省写「这一条来源没有可回看的阅读位置」——仍然**不**说「没有路由」。
   */
  notLinkableReason?: string | null
}

export function SourceBar({
  segments,
  status,
  label = '来源',
  actions,
  to,
  notLinkableReason,
}: SourceBarProps) {
  const inRouter = useInRouterContext()
  const visible = segments.filter((segment) => (segment.text ?? '').trim().length > 0)
  const statusText = (status ?? '').trim()
  if (visible.length === 0 && statusText.length === 0) return null

  const target = (to ?? '').trim()
  const { linkable, reason } = sourceBarLinkState({ inRouter, to, notLinkableReason })

  return (
    <div
      data-testid="source-bar"
      role="note"
      aria-label={`${label}（${linkable ? '可回到原文' : '不可点击'}）`}
      title={reason}
      className="flex flex-wrap items-baseline gap-x-2 gap-y-1 border-b border-[var(--border)] bg-[var(--surface-soft)] px-3 py-2 text-xs text-[var(--secondary)]"
    >
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-1">
        {visible.map((segment, index) => (
          <span key={segment.key} className="inline-flex min-w-0 items-baseline">
            {index > 0 ? <span aria-hidden="true">·&nbsp;</span> : null}
            <span
              data-testid={segment.testId}
              className={index === 0 ? 'min-w-0 break-words font-medium text-[var(--ink)]' : 'min-w-0 break-words'}
            >
              {segment.text}
            </span>
          </span>
        ))}
      </div>
      {statusText.length > 0 ? (
        <span
          data-testid="source-bar-status"
          className="rounded-control border border-[var(--border)] px-1.5 py-0.5 text-xs text-[var(--ink)]"
        >
          {statusText}
        </span>
      ) : null}
      {linkable ? (
        <Link
          data-testid="source-bar-link"
          className="underline decoration-[var(--border)] hover:text-[var(--primary)]"
          to={target}
        >
          回到原文
        </Link>
      ) : null}
      <span data-testid="source-bar-static" className="text-xs text-[var(--secondary)]">
        {reason}
      </span>
      {actions ? <span className="ml-auto">{actions}</span> : null}
    </div>
  )
}
