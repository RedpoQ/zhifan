/**
 * 单槽「下一步条」：底部唯一一条动作槽。
 *
 * 规则（`docs/ux/DESIGN_A_CONTENT_FIRST.md` §2.4）：
 * - **只从当前视图已加载的事实派生**（步骤由 `lib/workspace/next-step.ts` 的纯函数
 *   给出，本组件不读后端、不排序、不预测）；
 * - **失败态不派生**：没有步骤就整条不渲染——宁可不显示，也不猜；
 * - 同一时刻只有一个槽位。本轮没有做选区条，所以槽位只由下一步使用；一旦做了
 *   选区条，它必须覆盖本组件而不是与它并排堆叠（§2.5）。
 *
 * 两种步骤两种渲染，语义不同，不混用：
 * - `content` 步骤是**工作区内容**，渲染成按钮，点击交给宿主的 `onOpen`；
 * - `to` 步骤是**页面路由**（例如「还没有复习任务」→ `/review`），工作区外，
 *   渲染成链接。链接必须在没有路由的宿主里也能渲染（工作区视图可以在
 *   `RouterProvider` 之外挂载，见 `ReadingView` 的注释），所以先问
 *   `useInRouterContext()`：在有路由的宿主里用 `<Link>` 做客户端跳转，否则退回
 *   普通 `<a href>`，绝不抛错。
 *
 * 按钮只做「打开另一个内容引用」，不写后端：任何写操作仍归各自的领域服务。
 */

import { Link, useInRouterContext } from 'react-router-dom'

import type { ContentNextStep, NextStep } from '@/lib/workspace/next-step'

export type NextStepBarProps = {
  /** 派生出来的步骤；空数组/`null` 时整条不渲染（失败与未知都走这里）。 */
  steps: readonly NextStep[] | null
  /** 只有内容步骤会回调；页面链接由本组件自己渲染。 */
  onOpen: (step: ContentNextStep) => void
  /** 无障碍名称，默认「下一步」。 */
  label?: string
}

const STEP_CLASS =
  'rounded-control border border-[var(--border)] px-2 py-1 font-medium text-[var(--ink)] hover:bg-[var(--state-hover)]'

export function NextStepBar({ steps, onOpen, label = '下一步' }: NextStepBarProps) {
  if (!steps || steps.length === 0) return null

  return (
    <div
      data-testid="next-step-bar"
      role="group"
      aria-label={`${label}（只来自当前已加载的事实）`}
      className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] bg-[var(--panel-bg)] px-3 py-2 text-xs"
    >
      {steps.map((step) =>
        step.content ? (
          <button
            key={step.id}
            type="button"
            onClick={() => onOpen(step)}
            className={STEP_CLASS}
          >
            {step.label}
          </button>
        ) : (
          <NextStepLink key={step.id} to={step.to} label={step.label} />
        ),
      )}
    </div>
  )
}

/**
 * 页面链接：有路由就客户端跳转，没有就退回普通锚点。
 *
 * `useInRouterContext()` 在没有路由时返回 `false` 而不是抛错；`<Link>` 只在它为真时
 * 渲染，所以这里的条件渲染不会破坏 hook 顺序。
 */
function NextStepLink({ to, label }: { to: string; label: string }) {
  const inRouter = useInRouterContext()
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
